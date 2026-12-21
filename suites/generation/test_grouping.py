"""Numerator-grouping suite preparation and qualification; these never build an engine."""
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "src"))

import prepare_grouping  # noqa: E402
import validate_grouping  # noqa: E402
from gammabench.schema import SchemaError, validate_suite  # noqa: E402
from gammabench.sources import resolve_tools  # noqa: E402

CONTRACT = "numerator-grouped-full-diagrams-v1"
MODEL = "ab" * 32
PARTICLES = ("g", "u", "d", "t")


def source_id(source):
    return f"{source + 1:032x}"


def ungrouped(source):
    """One pre-grouping diagram; every source has its own particle and structural id."""
    return {"source_diagram": source, "name": f"GL{source}", "source_id": source_id(source), "structure": {
        "interactions": [[0, "V_1"], [1, "V_1"]],
        "edges": [[None, 0, "z", "incoming:0:0"], [0, 1, PARTICLES[source], None], [1, None, "z", "outgoing:1:0"]]}}


def member(name, source, ratio="1", value=(1.0, 0.0), overall="AutG(2)^-1", master=0, factor=("1/2", 0.5)):
    return {"name": name, "source_diagram": source, "source_id": source_id(source), "diagram": master, "ratio": ratio,
            "ratio_value": list(value), "overall_factor": overall, "overall_factor_reduced": factor[0],
            "overall_factor_value": [factor[1], 0.0]}


def synthetic():
    """Two groups over four ungrouped diagrams, one of which grouping removed as zero.

    GL1 is a singleton of weight -1, as in the committed workloads."""
    dump = {"contract": CONTRACT, "model_fingerprint": MODEL, "ungrouped": [ungrouped(source) for source in range(4)],
            "report": {"completed": True, "zero_numerator_count": "1"},
            "groups": [
                {"master": 0, "master_name": "GL0", "master_structure": ungrouped(0)["structure"],
                 "master_overall_factor": "NumeratorDependentGrouping(...)",
                 "master_overall_factor_reduced": "1/2-UFO::cw^2",
                 "master_overall_factor_value": [0.5 * (1 - 1.5555), 0.0],
                 "members": [member("GL0", 0), member("GL2", 2, "-2*UFO::cw^2", (-1.5555, 0.0))]},
                {"master": 1, "master_name": "GL1", "master_structure": ungrouped(1)["structure"],
                 "master_overall_factor": "Sign(-1)", "master_overall_factor_reduced": "-1",
                 "master_overall_factor_value": [-1.0, 0.0],
                 "members": [member("GL1", 1, master=1, overall="Sign(-1)", factor=("-1", -1.0))]},
            ]}
    result = {"status": "ok", "output_contract": CONTRACT, "case": "toy", "model_fingerprint": MODEL, "ungrouped_count": 4,
              "ungrouped_zero_numerator_count": "0", "group_count": 2, "member_count": 3,
              "group_size_histogram": {"1": 1, "2": 1}}
    case = {"name": "toy", "expected": validate_grouping.certify(result, dump)}
    return case, result, dump


def fixture_case(name="toy"):
    case = json.loads((HERE / "fixtures/grouping/cases/epem_z_ttx_nlo.json").read_text())
    case = copy.deepcopy(case)
    case["name"] = name
    return case


class QualificationTests(unittest.TestCase):
    def test_consistent_groups_qualify_with_partition_fingerprint(self):
        case, result, dump = synthetic()
        summary = validate_grouping.qualify(case, result, dump)
        self.assertEqual(summary["group_count"], 2)
        self.assertEqual(summary["member_count"], 3)
        self.assertEqual(summary["group_size_histogram"], {"1": 1, "2": 1})
        self.assertEqual(summary["zero_numerators_removed_by_grouping"], 1)
        self.assertEqual(summary["cancelled_member_count"], 0)
        self.assertEqual(summary["non_unit_ratio_count"], 1)
        self.assertEqual(summary["canonical_sha256"], case["expected"]["grouping_sha256"])

    def test_fingerprint_is_independent_of_emission_order(self):
        case, result, dump = synthetic()
        dump["ungrouped"].reverse()
        dump["groups"].reverse()
        dump["groups"][1]["members"].reverse()
        dump["groups"][0]["master"], dump["groups"][1]["master"] = 0, 1
        for group in dump["groups"]:
            for item in group["members"]:
                item["diagram"] = group["master"]
        self.assertEqual(validate_grouping.fingerprint(dump), case["expected"]["grouping_sha256"])

    def reject(self, mutate, message):
        case, result, dump = synthetic()
        mutate(case, result, dump)
        with self.assertRaisesRegex(validate_grouping.QualificationError, message):
            validate_grouping.qualify(case, result, dump)

    def test_equal_counts_and_histogram_with_another_partition_are_rejected(self):
        def regroup(case, result, dump):
            # Same counts, histogram and ratio values, but GL2 now joins GL1 instead of GL0.
            dump["groups"] = [
                {"master": 0, "master_name": "GL1", "master_structure": ungrouped(1)["structure"],
                 "master_overall_factor": "NumeratorDependentGrouping(...)",
                 "master_overall_factor_reduced": "1/2-UFO::cw^2", "master_overall_factor_value": [0.5 * (1 - 1.5555), 0.0],
                 "members": [member("GL1", 1), member("GL2", 2, "-2*UFO::cw^2", (-1.5555, 0.0))]},
                {"master": 1, "master_name": "GL0", "master_structure": ungrouped(0)["structure"],
                 "master_overall_factor": "Sign(-1)", "master_overall_factor_reduced": "-1",
                 "master_overall_factor_value": [-1.0, 0.0],
                 "members": [member("GL0", 0, master=1, overall="Sign(-1)", factor=("-1", -1.0))]},
            ]
            # Even with every evaluated value certified for it, the partition is another one.
            digest = case["expected"]["grouping_sha256"]
            case["expected"] = {**validate_grouping.certify(result, dump), "grouping_sha256": digest}
        self.reject(regroup, "canonical groups or factors")

    def test_changed_canonical_factor_is_rejected(self):
        self.reject(lambda case, result, dump: dump["groups"][0]["members"][1].update(ratio="-2*UFO::sw^2"),
                    "canonical groups or factors")

    def test_changed_evaluated_ratio_is_rejected(self):
        def change(case, result, dump):
            # Self-consistent provenance with another ratio value is still not the certified grouping.
            dump["groups"][0]["members"][1].update(ratio_value=[-1.6, 0.0])
            dump["groups"][0]["master_overall_factor_value"] = [0.5 * (1 - 1.6), 0.0]
        self.reject(change, "differs from certified")

    def test_unevaluable_ratio_is_rejected(self):
        self.reject(lambda case, result, dump: dump["groups"][0]["members"][1].update(
            ratio_value={"error": "missing variable p1"}), "did not evaluate")

    def test_swapped_ungrouped_identities_are_rejected(self):
        """Astra's finding: two structures exchanging their names keep every count and factor."""
        def swap(dump, *fields):
            first, second = dump["ungrouped"][:2]
            for field in fields:
                first[field], second[field] = second[field], first[field]
        # The members still carry the ids grouping propagated, so a renamed inventory contradicts them.
        self.reject(lambda case, result, dump: swap(dump, "source_id", "structure"), "GL0 has source_id")
        self.reject(lambda case, result, dump: swap(dump, "structure"), "GL0 left grouping with another structure")

        def by_name(dump):
            return {entry["name"]: entry for entry in dump["ungrouped"]}

        def rename_consistently(case, result, dump):
            swap(dump, "source_id", "structure")
            for group in dump["groups"]:
                for item in group["members"]:
                    item["source_id"] = by_name(dump)[item["name"]]["source_id"]
                group["master_structure"] = by_name(dump)[group["master_name"]]["structure"]
        # Renamed everywhere, the dump is consistent again and only the certificate tells them apart.
        self.reject(rename_consistently, "structural_inventory_sha256")
        case, result, dump = synthetic()
        rename_consistently(case, result, dump)
        self.assertNotEqual(validate_grouping.fingerprint(dump), case["expected"]["grouping_sha256"])

    def test_member_source_ids_must_match_the_inventory(self):
        def change(value):
            return lambda case, result, dump: dump["groups"][0]["members"][1].update(source_id=value)
        for value in (None, "f" * 32, source_id(1)):
            self.reject(change(value), "GL2 has source_id")
        self.reject(lambda case, result, dump: dump["groups"][0]["members"][1].update(source_diagram=3), "GL2 has source_diagram")

    def test_invalid_inventories_are_rejected(self):
        def change(**fields):
            return lambda case, result, dump: dump["ungrouped"][1].update(fields)
        self.reject(lambda case, result, dump: dump.pop("ungrouped"), "no ungrouped structural inventory")
        self.reject(change(source_id=source_id(0)), "repeats source_id")
        self.reject(change(source_id=None), "lacks a structural source_id")
        self.reject(change(source_diagram=0), "repeated source index")
        self.reject(change(name="GL0"), "distinct and nonempty")
        self.reject(change(structure=None), "lacks its structure")
        self.reject(lambda case, result, dump: dump["ungrouped"][1]["structure"]["edges"][1].__setitem__(0, 7),
                    "outside its vertices")

    def test_changed_structural_edge_is_rejected(self):
        self.reject(lambda case, result, dump: dump["ungrouped"][1]["structure"]["edges"][1].__setitem__(2, "b"),
                    "GL1 left grouping with another structure")

        def change(case, result, dump):
            # GL3 is in no group, so only the certified inventory covers it.
            dump["ungrouped"][3]["structure"]["edges"][1][2] = "b"
        self.reject(change, "structural_inventory_sha256")
        case, result, dump = synthetic()
        change(case, result, dump)
        self.assertNotEqual(validate_grouping.fingerprint(dump), case["expected"]["grouping_sha256"])

    def test_changed_model_fingerprint_is_rejected(self):
        def change(case, result, dump):
            result["model_fingerprint"] = dump["model_fingerprint"] = "cd" * 32
        self.reject(change, "model_fingerprint .* differs from the certified")
        self.reject(lambda case, result, dump: dump.update(model_fingerprint="cd" * 32), "timed RESULT model_fingerprint")
        self.reject(lambda case, result, dump: dump.update(model_fingerprint=""), "lacks a model fingerprint")
        case, result, dump = synthetic()
        change(case, result, dump)
        self.assertNotEqual(validate_grouping.fingerprint(dump), case["expected"]["grouping_sha256"])

    def test_consistent_sign_flip_of_master_and_member_is_rejected(self):
        """Astra's finding: -1 -> +1 in a singleton's master and member keeps the weighted sum."""
        def flip(dump, reduced):
            group = dump["groups"][1]
            self.assertEqual((group["master_overall_factor_value"], group["members"][0]["overall_factor_value"]),
                             ([-1.0, 0.0], [-1.0, 0.0]))
            group["master_overall_factor_value"] = group["members"][0]["overall_factor_value"] = [1.0, 0.0]
            if reduced:
                group["master_overall_factor_reduced"] = group["members"][0]["overall_factor_reduced"] = "1"

        self.reject(lambda case, result, dump: flip(dump, False), "GL1 overall factor evaluated to .* exactly -1")
        self.reject(lambda case, result, dump: flip(dump, True), "GL1 master factor .* differs from certified")

        def flip_with_edited_certificate(case, result, dump):
            flip(dump, True)
            case["expected"]["evaluated_master_factors"]["GL1"] = [1.0, 0.0]
            case["expected"]["evaluated_member_factors"]["GL1"] = [1.0, 0.0]
        # The digest commits to the evaluated values as well.
        self.reject(flip_with_edited_certificate, "canonical groups or factors")
        for reduced in (False, True):
            case, result, dump = synthetic()
            flip(dump, reduced)
            self.assertNotEqual(validate_grouping.fingerprint(dump), case["expected"]["grouping_sha256"])

    def test_every_evaluated_factor_is_certified(self):
        for field in ("evaluated_master_factors", "evaluated_member_factors"):
            self.reject(lambda case, result, dump: case["expected"][field].update(GL1=[1.0, 0.0]), "differs from certified")
            self.reject(lambda case, result, dump: case["expected"][field].pop("GL1"), field)

    def test_digest_ignores_only_the_last_bits_of_evaluated_factors(self):
        case, result, dump = synthetic()
        value = dump["groups"][0]["members"][1]["ratio_value"]
        value[0], value[1] = value[0] * (1 + 2e-16), -0.0
        self.assertEqual(validate_grouping.fingerprint(dump), case["expected"]["grouping_sha256"])
        value[0] *= 1 + 1e-8
        self.assertNotEqual(validate_grouping.fingerprint(dump), case["expected"]["grouping_sha256"])

    def test_master_factor_must_be_the_ratio_weighted_member_sum(self):
        self.reject(lambda case, result, dump: dump["groups"][0].update(master_overall_factor_value=[0.5, 0.0]),
                    "ratio-weighted member sum")

    def test_unevaluable_overall_factor_is_rejected(self):
        self.reject(lambda case, result, dump: dump["groups"][1]["members"][0].update(
            overall_factor_value={"error": "function AutG(1) is not in a parameter map"}), "did not evaluate")

    def test_master_ratio_must_be_one(self):
        self.reject(lambda case, result, dump: dump["groups"][1]["members"][0].update(ratio="2"),
                    "master ratio")

    def test_member_in_two_groups_is_rejected(self):
        self.reject(lambda case, result, dump: dump["groups"][1]["members"].append(member("GL2", 7, master=1)),
                    "more than one group")

    def test_member_of_another_master_is_rejected(self):
        self.reject(lambda case, result, dump: dump["groups"][0]["members"][1].update(diagram=1),
                    "another master")

    def test_uncertified_vanishing_group_members_are_rejected(self):
        # One fewer exact zero means one diagram vanished with a removed group instead.
        self.reject(lambda case, result, dump: dump["report"].update(zero_numerator_count="0"),
                    "zero_numerators_removed_by_grouping 0 differs")

    def test_certified_vanishing_group_members_qualify(self):
        case, result, dump = synthetic()
        dump["report"]["zero_numerator_count"] = "0"
        case["expected"] = validate_grouping.certify(result, dump)
        summary = validate_grouping.qualify(case, result, dump)
        self.assertEqual((summary["zero_numerators_removed_by_grouping"], summary["cancelled_member_count"]), (0, 1))

    def test_more_members_and_zeros_than_ungrouped_diagrams_are_rejected(self):
        self.reject(lambda case, result, dump: dump["report"].update(zero_numerator_count="2"),
                    "exceed the ungrouped diagrams")

    def test_timed_result_must_match_dump(self):
        self.reject(lambda case, result, dump: result.update(group_size_histogram={"1": 2}),
                    "timed RESULT group_size_histogram")

    def test_certified_counts_are_enforced(self):
        self.reject(lambda case, result, dump: case["expected"].update(group_count=3), "certified")

    def test_incomplete_generation_is_rejected(self):
        self.reject(lambda case, result, dump: dump["report"].update(completed=False), "did not complete")


FAKE_ADAPTER = """#!{python}
import json, os, pathlib, sys
case = json.loads(pathlib.Path(os.environ["BENCH_CASE_FILE"]).read_text())
pathlib.Path(sys.argv[3]).write_text(json.dumps(case["dump"]))
print("RESULT " + json.dumps({{**case["result"], "used_case_file": os.environ["BENCH_CASE_FILE"]}}))
"""


class CommandTests(unittest.TestCase):
    def validate(self, temp, argv, environment):
        binary = temp / "adapter"
        binary.write_text(FAKE_ADAPTER.format(python=sys.executable))
        binary.chmod(0o755)
        output = io.StringIO()
        with mock.patch.dict(os.environ, environment), redirect_stdout(output):
            if not environment:
                os.environ.pop("BENCH_CASE_FILE", None)
            validate_grouping.main(["--binary", str(binary), "--case", "toy", "--dump", str(temp / "dump.json"), *argv])
        return json.loads(output.getvalue().removeprefix("RESULT "))

    def test_case_file_argument_is_the_workload_the_adapter_runs(self):
        case, result, dump = synthetic()
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp).resolve()
            chosen, other = temp / "chosen.json", temp / "other.json"
            chosen.write_text(json.dumps({**case, "result": result, "dump": dump}))
            other.write_text(json.dumps({"name": "another workload"}))
            relative = os.path.relpath(chosen)
            # An unset variable and one naming another workload both yield to --case-file.
            for environment in ({}, {"BENCH_CASE_FILE": str(other)}):
                for argument in (str(chosen), relative):
                    qualified = self.validate(temp, ["--case-file", argument], environment)
                    self.assertEqual(qualified["used_case_file"], str(chosen))
                    self.assertEqual(qualified["canonical_sha256"], case["expected"]["grouping_sha256"])
            # The prepared suite passes only the variable.
            self.assertEqual(self.validate(temp, [], {"BENCH_CASE_FILE": str(chosen)})["used_case_file"], str(chosen))


class CaseTests(unittest.TestCase):
    def test_committed_fixtures_are_complete_and_certified(self):
        cases = prepare_grouping.load_cases(prepare_grouping.FIXTURES)
        self.assertEqual(set(cases), {"epem_z_ttx_nlo", "epem_az_ttx_nlo", "epem_z_ttx_nnlo", "epem_az_ttx_nnlo"})
        for case in cases.values():
            self.assertEqual(case["grouping"]["mode"], "up_to_scalar")
            self.assertIs(case["grouping"]["fully_numerical_substitution"], False)
            self.assertIn(" z ", case["process"])
            self.assertEqual(case["model"]["massless_particles"], ["d", "u", "s", "c", "b"])
            self.assertGreater(case["expected"]["ungrouped_count"], case["expected"]["group_count"])

    def invalid(self, mutate, message):
        case = fixture_case()
        mutate(case)
        with self.assertRaisesRegex(ValueError, message):
            prepare_grouping.validate_case(case, "toy")

    def test_single_sample_scalar_grouping_is_rejected(self):
        self.invalid(lambda case: case["grouping"].update(number_of_numerical_samples=1), "cannot certify")

    def test_missing_certified_output_is_rejected(self):
        self.invalid(lambda case: case.pop("expected"), "certified expected output")

    def test_counts_without_partition_fingerprint_are_rejected(self):
        self.invalid(lambda case: case["expected"].pop("grouping_sha256"), "grouping_sha256")

    def test_missing_input_and_factor_certificates_are_rejected(self):
        for field in ("model_fingerprint", "structural_inventory_sha256", "evaluated_master_factors", "evaluated_member_factors"):
            self.invalid(lambda case: case["expected"].pop(field), field)
        self.invalid(lambda case: case["expected"]["evaluated_member_factors"].popitem(), "evaluated_member_factors")

    def test_unaccounted_ungrouped_diagrams_are_rejected(self):
        self.invalid(lambda case: case["expected"].update(cancelled_member_count=case["expected"]["cancelled_member_count"] + 1),
                     "account for every ungrouped")

    def test_inconsistent_histogram_is_rejected(self):
        self.invalid(lambda case: case["expected"].update(group_count=case["expected"]["group_count"] + 1),
                     "histogram does not sum")

    def test_implicit_topology_is_rejected(self):
        self.invalid(lambda case: case["topology"].pop("snails"), "every veto")

    def test_other_models_are_rejected(self):
        self.invalid(lambda case: case["model"].update(builtin="qed"), "standard_model")

    def test_unknown_case_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown grouping cases"):
            prepare_grouping.load_cases(prepare_grouping.FIXTURES, ["missing"])


class PinTests(unittest.TestCase):
    def test_grouping_pins_are_separate_from_historical_generation_pins(self):
        historical = json.loads((HERE.parents[1] / "tools.lock.json").read_text())["tools"]
        self.assertEqual(historical["gammaloop"]["revision"], "d83bfc69055908a64808ffbbe7ea345b5f5a8ec5")
        grouping = json.loads(prepare_grouping.LOCK.read_text())["tools"]
        self.assertEqual(grouping["gammaloop-base"]["revision"], "5b455a141582e5d1e479d7974ff6a0777c2367b4")
        self.assertEqual(grouping["gammaloop-candidate"]["revision"], "d2a7ff93262aee5067aea9207c0165a703fc508b")
        for tool in grouping.values():
            self.assertEqual(tool["kind"], "git")

    def test_variants_require_distinct_labels_and_pins(self):
        self.assertEqual(prepare_grouping.parse_variants(["base=a", "candidate=b"]), {"base": "a", "candidate": "b"})
        for values in (["base=a", "base=b"], ["base=a", "candidate=a"], ["Base=a"], ["base"], []):
            with self.assertRaises(ValueError):
                prepare_grouping.parse_variants(values)

    def test_binding_guards(self):
        lock = json.loads(prepare_grouping.LOCK.read_text())["tools"]
        good = {name: {**tool, "resolved_revision": tool["revision"], "dirty": False} for name, tool in lock.items()}
        prepare_grouping.check_bindings(good, lock, list(lock))
        for mutate, message in (
            (lambda b: b["gammaloop-base"].update(revision="a" * 40), "tools-lock declaration"),
            (lambda b: b["gammaloop-base"].update(resolved_revision="a" * 40), "Actual gammaloop-base Git revision"),
            (lambda b: b["gammaloop-candidate"].update(dirty=True), "clean immutable"),
            (lambda b: b.pop("gammaloop-candidate"), "no resolved source binding"),
        ):
            bindings = copy.deepcopy(good)
            mutate(bindings)
            with self.assertRaisesRegex(ValueError, message):
                prepare_grouping.check_bindings(bindings, lock, list(lock))
        with self.assertRaisesRegex(ValueError, "not declared"):
            prepare_grouping.check_bindings(good, lock, ["gammaloop"])


def git_revision(checkout):
    """Commit a synthetic checkout and return its revision."""
    git = lambda *argv: subprocess.run(["git", "-C", str(checkout), *argv], check=True, capture_output=True, text=True)
    git("init", "--quiet")
    git("add", ".")
    git("-c", "user.name=test", "-c", "user.email=test@example.invalid", "commit", "--quiet", "-m", "fixture")
    return git("rev-parse", "HEAD").stdout.strip()


SEED_LOCK = """version = 4

[[package]]
name = "serde"
version = "1.0.228"
source = "registry+https://github.com/rust-lang/crates.io-index"
checksum = "9a8e94ea"

[[package]]
name = "symbolica"
version = "3.0.2"
source = "git+https://github.com/symbolica-dev/symbolica?branch=community#f2ed1385"

[[package]]
name = "unused"
version = "0.1.0"
"""
# Resolves like Cargo: adds the adapter to the seeded lock, optionally with other edits, and
# writes the binary where --target-dir, then CARGO_TARGET_DIR, then ./target says.
FAKE_CARGO = """#!{python}
import json, os, pathlib, sys
argv = sys.argv[1:]
with open({log!r}, "a") as log:
    log.write(json.dumps(argv) + "\\n")
if argv[0] == "build":
    lock = pathlib.Path("Cargo.lock")
    text = lock.read_text()
    for old, new in json.loads({edits!r}):
        assert old in text
        text = text.replace(old, new)
    lock.write_text(text + '\\n[[package]]\\nname = "{package}"\\nversion = "0.1.0"\\n')
    target = argv[argv.index("--target-dir") + 1] if "--target-dir" in argv else os.environ.get("CARGO_TARGET_DIR", "target")
    release = pathlib.Path(target) / "release"
    release.mkdir(parents=True)
    (release / "{package}").write_text("adapter for " + os.getcwd())
elif argv[0] == "metadata":
    print("{{}}")
else:
    print("cargo 0.0.0")
"""


def fake_gammaloop(root):
    """A minimal checkout exposing the crates and workspace tables the adapter consumes."""
    for name in ("feynkit-generator", "feynkit-graph", "feynkit-model"):
        crate = root / "crates" / name
        crate.mkdir(parents=True)
        (crate / "Cargo.toml").write_text(f'[package]\nname = "{name}"\nversion = "0.1.0"\n')
    (root / "vendor/numerica").mkdir(parents=True)
    (root / "Cargo.toml").write_text(
        '[workspace]\nmembers = ["crates/*"]\n\n[workspace.dependencies]\n'
        'symbolica = { version = "3.0.2", default-features = false }\n\n[patch.crates-io]\n'
        'symbolica = { git = "https://github.com/symbolica-dev/symbolica", branch = "community" }\n'
        'numerica = { path = "vendor/numerica" }\n')
    (root / "Cargo.lock").write_text(SEED_LOCK)


class PreparationTests(unittest.TestCase):
    def test_manifest_reuses_checkout_crates_dependency_pins_and_patches(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_gammaloop(root)
            manifest = tomllib.loads(prepare_grouping.cargo_manifest(root))
        self.assertEqual(manifest["workspace"], {})
        self.assertEqual(manifest["dependencies"]["feynkit-generator"]["path"], str(root / "crates/feynkit-generator"))
        self.assertEqual(manifest["dependencies"]["symbolica"], {"version": "3.0.2", "default-features": False})
        patches = manifest["patch"]["crates-io"]
        self.assertEqual(patches["symbolica"]["branch"], "community")
        self.assertEqual(patches["numerica"]["path"], str((root / "vendor/numerica").resolve()))
        self.assertEqual(manifest["profile"]["release"]["opt-level"], 3)

    def test_manifest_rejects_checkouts_without_staged_feynkit(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            fake_gammaloop(root)
            (root / "crates/feynkit-model/Cargo.toml").unlink()
            with self.assertRaisesRegex(ValueError, "staged FeynKit API"):
                prepare_grouping.cargo_manifest(root)

    def test_locked_source_reports_resolved_symbolica(self):
        with tempfile.TemporaryDirectory() as temp:
            fake_gammaloop(Path(temp))
            text = (Path(temp) / "Cargo.lock").read_text()
        self.assertEqual(prepare_grouping.locked_source(text, "symbolica"),
                         ["git+https://github.com/symbolica-dev/symbolica?branch=community#f2ed1385"])

    def suite(self):
        cases = prepare_grouping.load_cases(prepare_grouping.FIXTURES)
        lock = json.loads(prepare_grouping.LOCK.read_text())["tools"]
        variants = prepare_grouping.parse_variants(list(prepare_grouping.DEFAULT_VARIANTS))
        tools = {label: {"kind": "executable", "path": f"/adapters/{label}", "version": "adapter", "sha256": "0" * 64}
                 for label in variants}
        return prepare_grouping.suite_definition(Path("/prepared"), cases, variants, lock, tools, {"built": True}, 1)

    def test_prepared_suite_validates_and_pairs_variants(self):
        suite = validate_suite(self.suite())
        self.assertEqual(suite["id"], "generation-grouping")
        self.assertEqual(set(suite["contracts"]), {CONTRACT})
        self.assertEqual(suite["metrics"]["grouping_ns"]["result_field"], "grouping_ns")
        self.assertIn("process_wall_ns", suite["metrics"])
        self.assertEqual(len(suite["tasks"]), 8)
        by_case = {}
        for task in suite["tasks"]:
            by_case.setdefault(task["case"], []).append(task)
            self.assertEqual(task["engine"], "feynkit")
            self.assertEqual(task["validation_equivalence_fields"], ["canonical_sha256"])
            self.assertEqual(task["workload_inputs"], ["case.json"])
            self.assertEqual(task["tool_ids"], ["gammaloop-" + task["variant"], "driver-" + task["variant"]])
            self.assertEqual(task["argv"][1:], [task["case"], "grouped"])
            self.assertIn("group_size_histogram", task["expected"])
            self.assertEqual(task["environment"]["BENCH_THREADS"], "1")
        for tasks in by_case.values():
            self.assertEqual({task["variant"] for task in tasks}, {"base", "candidate"})
            self.assertEqual(len({json.dumps(task["expected"], sort_keys=True) for task in tasks}), 1)
        self.assertEqual(suite["tools"]["gammaloop-candidate"]["revision"], "d2a7ff93262aee5067aea9207c0165a703fc508b")

    def test_prepared_suite_schema_rejects_inputs_outside_the_suite(self):
        suite = self.suite()
        suite["tasks"][0]["inputs"]["case.json"] = "../case.json"
        with self.assertRaises(SchemaError):
            validate_suite(suite)

    def test_locked_dependencies_may_only_shrink(self):
        adapter = f'\n[[package]]\nname = "{prepare_grouping.PACKAGE}"\nversion = "0.1.0"\n'
        unused = '\n[[package]]\nname = "unused"\nversion = "0.1.0"\n'
        self.assertEqual(prepare_grouping.check_locked_dependencies(SEED_LOCK, SEED_LOCK.replace(unused, "") + adapter),
                         {"seed_package_count": 3, "resolved_package_count": 2, "unused_seed_package_count": 1})
        for old, new, message in (
            ("1.0.228", "1.0.229", r"serde resolved to \('1.0.229'.*pinned \[\('1.0.228'"),
            ("#f2ed1385", "#ea07d9ab", "symbolica resolved to .*ea07d9ab.*pinned .*f2ed1385"),
            ("registry+https://github.com/rust-lang/crates.io-index", "registry+https://example.invalid/index", "serde resolved"),
            ("9a8e94ea", "00000000", "serde resolved to .*00000000"),
            ('name = "unused"', 'name = "extra"', "extra resolved to .*pinned nowhere"),
        ):
            with self.assertRaisesRegex(ValueError, message):
                prepare_grouping.check_locked_dependencies(SEED_LOCK, SEED_LOCK.replace(old, new) + adapter)
        with self.assertRaisesRegex(ValueError, "does not contain the adapter"):
            prepare_grouping.check_locked_dependencies(SEED_LOCK, SEED_LOCK)
        # Only the local adapter package itself is exempt, not a published one of that name.
        with self.assertRaisesRegex(ValueError, "does not contain the adapter"):
            prepare_grouping.check_locked_dependencies(SEED_LOCK, SEED_LOCK + adapter + 'source = "registry+https://example.invalid"\n')

    def build(self, temp, edits=()):
        """Run a complete --build preparation against a fake Cargo with CARGO_TARGET_DIR exported."""
        checkout, bin_dir, log = temp / "gammaloop", temp / "bin", temp / "cargo.log"
        checkout.mkdir()
        bin_dir.mkdir()
        fake_gammaloop(checkout)
        revision = git_revision(checkout)
        (bin_dir / "cargo").write_text(FAKE_CARGO.format(python=sys.executable, log=str(log), edits=json.dumps(edits),
                                                         package=prepare_grouping.PACKAGE))
        (bin_dir / "cargo").chmod(0o755)
        tools = {name: {"kind": "git", "url": "https://example.invalid/gammaloop.git", "revision": revision}
                 for name in ("gammaloop-base", "gammaloop-candidate")}
        (temp / "lock.json").write_text(json.dumps({"schema_version": 1, "tools": tools}))
        bindings = resolve_tools(tools, list(tools), cache_dir=temp / "cache", overrides={name: checkout for name in tools})
        (temp / "resolved.json").write_text(json.dumps({"tools": bindings}))
        completed = subprocess.run(
            [sys.executable, str(HERE / "prepare_grouping.py"), "--resolved-tools", str(temp / "resolved.json"),
             "--tools-lock", str(temp / "lock.json"), "--output", str(temp / "prepared"), "--cases", "epem_z_ttx_nlo", "--build"],
            capture_output=True, text=True,
            env={**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", "CARGO_TARGET_DIR": str(temp / "elsewhere")})
        return completed, [json.loads(line) for line in log.read_text().splitlines()]

    def test_builds_ignore_an_exported_target_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp).resolve()
            completed, calls = self.build(temp)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            targets = [argv[argv.index("--target-dir") + 1] for argv in calls if argv[0] == "build"]
            drivers = temp / "prepared/drivers"
            self.assertEqual(targets, [str(drivers / label / "target") for label in ("base", "candidate")])
            self.assertFalse((temp / "elsewhere").exists())
            suite = json.loads((temp / "prepared/suite.json").read_text())
            receipt = json.loads((temp / "prepared/build-receipt.json").read_text())
            for label in ("base", "candidate"):
                binary = drivers / label / "target/release" / prepare_grouping.PACKAGE
                self.assertEqual(suite["tools"]["driver-" + label]["path"], str(binary))
                self.assertEqual(receipt["variant_receipts"][label]["binary_sha256"], hashlib.sha256(binary.read_bytes()).hexdigest())
                self.assertEqual(receipt["variant_receipts"][label]["locked_dependencies"]["resolved_package_count"], 3)

    def test_build_that_resolves_another_dependency_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp).resolve()
            completed, _ = self.build(temp, [["1.0.228", "1.0.229"]])
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("Built Cargo.lock differs", completed.stderr)
            self.assertFalse((temp / "prepared/suite.json").exists())

    def test_plan_only_preparation_from_resolved_clean_sources(self):
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp)
            checkout = temp / "gammaloop"
            checkout.mkdir()
            fake_gammaloop(checkout)
            revision = git_revision(checkout)
            lock = {"schema_version": 1, "tools": {
                name: {"kind": "git", "url": "https://example.invalid/gammaloop.git", "revision": revision}
                for name in ("gammaloop-base", "gammaloop-candidate")}}
            lock_path = temp / "lock.json"
            lock_path.write_text(json.dumps(lock))
            bindings = resolve_tools(lock["tools"], list(lock["tools"]), cache_dir=temp / "cache",
                                     overrides={name: checkout for name in lock["tools"]})
            resolved = temp / "resolved.json"
            resolved.write_text(json.dumps({"tools": bindings}))
            output = temp / "prepared"
            command = [sys.executable, str(HERE / "prepare_grouping.py"), "--resolved-tools", str(resolved),
                       "--tools-lock", str(lock_path), "--output", str(output), "--cases", "epem_z_ttx_nlo"]
            completed = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(json.loads(completed.stdout)["status"], "prepared-build-plan")
            plan = json.loads((output / "preparation.json").read_text())
            self.assertFalse(plan["built"])
            self.assertEqual(set(plan["variants"]), {"base", "candidate"})
            self.assertEqual(set(plan["case_sha256"]), {"epem_z_ttx_nlo"})
            for label in ("base", "candidate"):
                driver = output / "drivers" / label
                self.assertEqual((driver / "Cargo.lock").read_bytes(), (checkout / "Cargo.lock").read_bytes())
                self.assertIn(str(checkout.resolve() / "crates/feynkit-generator"), (driver / "Cargo.toml").read_text())
                self.assertEqual(plan["adapter_sha256"]["drivers/grouping/src/main.rs"],
                                 hashlib.sha256((driver / "src/main.rs").read_bytes()).hexdigest())
                # Not the repository's older time, which Cargo could take for an already built adapter.
                self.assertGreaterEqual((driver / "src/main.rs").stat().st_mtime_ns, lock_path.stat().st_mtime_ns)
            self.assertTrue((output / "validate_grouping.py").is_file())
            self.assertFalse((output / "suite.json").exists())
            # A mismatching pin is rejected before anything is written.
            lock["tools"]["gammaloop-base"]["revision"] = "a" * 40
            lock_path.write_text(json.dumps(lock))
            command[command.index(str(output))] = str(temp / "must-not-be-created")
            completed = subprocess.run(command, capture_output=True, text=True)
            self.assertNotEqual(completed.returncode, 0)
            self.assertIn("tools-lock declaration", completed.stderr)
            self.assertFalse((temp / "must-not-be-created").exists())


if __name__ == "__main__":
    unittest.main()
