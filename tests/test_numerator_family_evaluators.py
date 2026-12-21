"""numerator-family-evaluators: validator, multi-repeat histories and revision pairs.

A stand-in `gammaloop` replays the frozen reference values through the real
validator and runner, so every check here runs without GammaLoop or a licence.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from gammabench.report import analyze
from gammabench.runner import run
from gammabench.schema import SchemaError
from gammabench.snapshot import load, sha256, verify, write_json
from gammabench.variants import assemble

REPOSITORY = Path(__file__).resolve().parents[1]
SUITE = REPOSITORY / "suites" / "numerator-family-evaluators"
GAMMALOOP_URL = "https://github.com/alphal00p/gammaloop.git"

# Generation writes one summary; `inspect` writes each requested fixed point's
# frozen reference value. FAKE_GAMMALOOP_FAULT injects malformed outputs.
FAKE = """#!{python} -I
# stand-in gammaloop REVISION
import json, os, shlex, sys, tomllib
from pathlib import Path

arguments = sys.argv[1:]
if arguments == ["--version"]:
    print("gammaLoop stand-in REVISION")
    raise SystemExit
state, card = Path(arguments[arguments.index("-s") + 1]), Path(arguments[-1])
cases = json.loads(Path("reference.json").read_text())["cases"]
fault = os.environ.get("FAKE_GAMMALOOP_FAULT", "")

def selected(words):
    process, integrand = words[words.index("-p") + 1], words[words.index("-i") + 1]
    return next(case for case in cases.values() if (case["process"], case["integrand"]) == (process, integrand))

written = []
for command in tomllib.loads(card.read_text())["commands"]:
    words = shlex.split(command)
    if words[:2] == ["generate", "existing"]:
        state.mkdir(parents=True, exist_ok=True)
        reports = [{"graph_name": name, "stats": {"evaluator_count": 1}} for name in selected(words)["graphs"]]
        (state / "generation_summary.json").write_text(json.dumps({"reports": reports}))
    elif words[:1] == ["inspect"]:
        start = words.index("-x") + 1
        end = next(i for i in range(start, len(words)) if words[i].startswith("-"))
        x = [float(value) for value in words[start:end]]
        value = next(point["value"] for point in selected(words)["points"] if point["x"] == x)
        result = {"re": False if fault == "bool" else value[0], "im": value[1]}
        output = Path(words[words.index("--json-output") + 1])
        output.write_text(json.dumps({"evaluation": {"integrand_result": result, "parameterization_jacobian": 1.0}}))
        written.append(output)
if fault == "extra" and written:
    (written[0].parent / "SingleParametric-99.json").write_text(written[0].read_text())
if fault == "missing" and written:
    written[-1].unlink()
"""


def canonical_sha256(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


class NumeratorFamilyEvaluatorTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.python = Path(sys.executable).resolve()

    def gammaloop(self, revision):
        cli = self.root / "store" / (revision[:12] + "-gammabench-gammaloop-cli")
        path = cli / "bin" / "gammaloop"
        if not path.exists():
            path.parent.mkdir(parents=True)
            path.write_text(FAKE.replace("{python}", str(self.python)).replace("REVISION", revision))
            path.chmod(0o755)
        return cli, path

    def package(self, label, revision, *, change=None, validator_suffix="", opt_level=3):
        """A sealed package laid out and receipted as nix/numerator-family-evaluators.nix does."""
        root = self.root / label
        for directory in ("cards", "fixtures"):
            shutil.copytree(SUITE / directory, root / directory)
        shutil.copyfile(SUITE / "reference.json", root / "reference.json")
        (root / "validate.py").write_text((SUITE / "validate.py").read_text() + validator_suffix)
        cli, gammaloop = self.gammaloop(revision)
        definition = json.loads((SUITE / "suite.json").read_text())
        if change:
            change(definition)
        # As builtins.hashFile of the source suite.json, before tools are bound.
        definition_sha256 = canonical_sha256(definition)
        tools = definition["tools"]
        tools["gammaloop"].update(path=str(gammaloop), version=revision)
        tools["python"].update(path=str(self.python), version="Python")
        definition["nix_build_receipt"] = "nix-build-receipt.json"
        profile = {"name": "release", "opt_level": opt_level, "lto": "fat", "codegen_units": 16, "debug": False,
                   "panic": "unwind", "debug_assertions": False, "overflow_checks": False,
                   "declared": {"lto": "fat", **({} if opt_level == 3 else {"opt-level": opt_level})},
                   "edition": "2021"}
        infrastructure = {"system": "x86_64-linux", "nixpkgs": {"revision": "e" * 40, "nar_hash": "sha256-nixpkgs"},
                          "toolchain": {"path": "/nix/store/fixed-rust", "derivation": "/nix/store/fixed-rust.drv"},
                          "hyperfine": {"version": "2.0.0", "revision": "c" * 40},
                          "framework_sha256": "f" * 64}
        receipt = {
            "schema_version": 1,
            "sources": {"gammaloop-evaluators": {
                "kind": "git", "url": GAMMALOOP_URL, "url_kind": "canonical-project",
                "canonical_project_url": GAMMALOOP_URL, "revision": revision,
                "nar_hash": "sha256-" + revision, "store_path": "/nix/store/" + revision + "-source"}},
            "subjects": {"gammaloop": "gammaloop-evaluators"},
            "build": {**infrastructure, "profile": profile,
                      "adapter": {"path": str(cli), "derivation": str(cli) + ".drv"}},
            "comparison_context": {
                "profile": profile, **{key: infrastructure[key] for key in
                                       ("toolchain", "nixpkgs", "hyperfine", "framework_sha256")},
                "benchmark_definition_sha256": definition_sha256,
                "python": str(self.python.parent.parent),
                "harness_sha256": sha256(root / "validate.py"),
                "reference_sha256": sha256(root / "reference.json"),
                "cards_sha256": {path.name: sha256(path) for path in sorted((root / "cards").iterdir())},
                "fixtures_sha256": {path.name: sha256(path) for path in sorted((root / "fixtures").iterdir())}}}
        write_json(root / "suite.json", definition)
        write_json(root / "nix-build-receipt.json", receipt)
        subprocess.run([str(self.python), str(REPOSITORY / "nix" / "seal-package.py"), str(root)], check=True)
        return root

    def capture(self, suite, name, repeats):
        snapshot = run(suite, self.root / name, backend="python", repeats=repeats, warmups=1, timeout=120)
        verify(snapshot)
        self.assertEqual(load(snapshot)["validation"]["status"], "passed")
        return snapshot

    def validate(self, fault=""):
        work = self.root / ("validate-" + (fault or "clean"))
        work.mkdir()
        for path in (SUITE / "cards" / "gl1-thermal-tensors.toml",
                     SUITE / "fixtures" / "gluon-self-energy-gl1.dot", SUITE / "reference.json"):
            shutil.copyfile(path, work / path.name)
        _, gammaloop = self.gammaloop("a" * 40)
        return subprocess.run(
            [str(self.python), "-I", str(SUITE / "validate.py"), "--gammaloop", str(gammaloop),
             "--case", "gl1-thermal-tensors", "--reference", str(work / "reference.json"), "--work-dir", str(work)],
            capture_output=True, text=True, env={**os.environ, "FAKE_GAMMALOOP_FAULT": fault})

    def test_validator_requires_exact_numeric_inspect_outputs(self):
        clean = self.validate()
        self.assertEqual(clean.returncode, 0, clean.stderr)
        result = json.loads(next(line for line in clean.stdout.splitlines() if line.startswith("RESULT "))[7:])
        self.assertTrue(result["qualified"])
        self.assertEqual(result["graphs"], ["GL1"])
        # GL1's real parts are ~1e-17 under an absolute 1e-14 floor: a JSON
        # `false` component must be rejected before it could pass as zero.
        for fault, message in (("bool", "finite JSON numbers"), ("extra", "unexpected ['SingleParametric-99.json']"),
                               ("missing", "missing ['SingleParametric-")):
            with self.subTest(fault=fault):
                failed = self.validate(fault)
                self.assertEqual(failed.returncode, 1)
                self.assertIn(message, failed.stderr)
                self.assertNotIn("RESULT ", failed.stdout)

    def test_five_repeat_captures_share_one_history_context_across_revisions(self):
        histories = {}
        for label, revision in (("main", "a" * 40), ("candidate", "b" * 40)):
            snapshot = self.capture(self.package(label, revision) / "suite.json", label + "-snapshot", repeats=5)
            measured = [row for row in load(snapshot)["records"] if row["phase"] == "measure"]
            self.assertEqual(len(measured), 10)
            # The timed command names per-repeat work directories.
            self.assertEqual(len({tuple(row["command"]) for row in measured}), 10)
            series = [item for item in analyze([snapshot])["series"] if item["metric"] == "process_wall_ns"]
            self.assertEqual({item["task"] for item in series}, {"gl297-nnlo-thresholds", "gl1-thermal-tensors"})
            for item in series:
                self.assertEqual(item["count"], 5)
                self.assertEqual(item["history"]["reason"], "")
                self.assertEqual(item["history"]["revision"], revision)
                runtime = item["history"]["context"]["runtime"]
                self.assertEqual(len(runtime), 1)
                self.assertEqual(runtime[0]["command"], ["{tool:gammaloop}", "--clean-state", "-s", "{workdir}/state",
                                                         "{workdir}/" + item["task"] + ".toml"])
                histories[label, item["task"]] = item["history"]
        for task in ("gl297-nnlo-thresholds", "gl1-thermal-tensors"):
            self.assertEqual(histories["main", task]["context"], histories["candidate", task]["context"])
            self.assertNotEqual(histories["main", task]["evidence"], histories["candidate", task]["evidence"])

    def test_revision_pairs_require_identical_timed_command_and_validator(self):
        main = self.package("main", "a" * 40)
        candidate = self.package("candidate", "b" * 40)
        flagged = self.package("flagged", "b" * 40, change=lambda definition: [
            task["argv"].insert(1, "--no-save-state") for task in definition["tasks"]])
        weakened = self.package("weakened", "b" * 40, validator_suffix="\n# weakened\n")
        for other in (flagged, weakened):
            with self.subTest(package=other.name):
                with self.assertRaisesRegex(SchemaError, "identical task commands, validators"):
                    assemble(self.root / ("rejected-" + other.name), {"main": main, "candidate": other})

        def pairs(name, tamper=None):
            path = assemble(self.root / name, {"main": main, "candidate": candidate})
            if tamper:
                tamper(path)
            snapshot = self.capture(path / "suite.json", name + "-snapshot", repeats=2)
            return [pair for pair in analyze([snapshot], baseline="main")["comparisons"]
                    if pair["metric"] == "process_wall_ns"]

        comparable = pairs("paired")
        self.assertEqual(sorted(pair["case"] for pair in comparable), ["gl1-thermal-tensors", "gl297-nnlo-thresholds"])
        self.assertTrue(all(pair["status"] == "comparable" and pair["ratio"]["count"] == 2
                            for pair in comparable), [pair["reasons"] for pair in comparable])

        # An assembled suite edited after assembly is still caught by the report.
        def timed_flag(path):
            suite = json.loads((path / "suite.json").read_text())
            for task in suite["tasks"]:
                if task["variant"] == "candidate":
                    task["argv"].insert(1, "--no-save-state")
            write_json(path / "suite.json", suite)

        def validator(path):
            receipt = json.loads((path / "nix-build-receipt.json").read_text())
            receipt["build"]["variants"]["candidate"]["receipt"]["comparison_context"]["harness_sha256"] = "9" * 64
            write_json(path / "nix-build-receipt.json", receipt)

        # The copied validator is weakened after assembly while every receipt
        # and declared digest still agrees: the executed file content differs.
        def executed_validator(path):
            copied = path / "variants" / "candidate" / "validate.py"
            copied.write_text(copied.read_text() + "\n# weakened after assembly\n")

        # A renamed original variant with another build profile is still a
        # revision of the same original task, held to the same fixed harness.
        def renamed_variant(path):
            receipt = json.loads((path / "nix-build-receipt.json").read_text())
            variant = receipt["build"]["variants"]["candidate"]
            variant["original_task_variants"] = {task: "cli-generation-v2" for task in variant["original_task_variants"]}
            for section in (variant["receipt"]["build"], variant["receipt"]["comparison_context"]):
                section["profile"] = {**section["profile"], "opt_level": 1}
            write_json(path / "nix-build-receipt.json", receipt)

        # Without the candidate's task-to-receipt mapping, and with another
        # build profile, its history is unknown: the pair fails closed.
        def unmapped_variant(path):
            receipt = json.loads((path / "nix-build-receipt.json").read_text())
            variant = receipt["build"]["variants"]["candidate"]
            variant.pop("original_task_variants")
            for section in (variant["receipt"]["build"], variant["receipt"]["comparison_context"]):
                section["profile"] = {**section["profile"], "opt_level": 1}
            write_json(path / "nix-build-receipt.json", receipt)

        suppressed = pairs("tampered-unmapped_variant", unmapped_variant)
        self.assertEqual(len(suppressed), 2)
        for pair in suppressed:
            self.assertEqual(pair["status"], "suppressed")
            self.assertEqual(pair["pairs"], [])
            self.assertTrue(any("fixed harness cannot be verified" in reason for reason in pair["reasons"]),
                            pair["reasons"])

        for tamper, field in ((timed_flag, "declaration"), (validator, "comparison_context"),
                              (executed_validator, "validation"), (renamed_variant, "implementation")):
            with self.subTest(tamper=tamper.__name__):
                suppressed = pairs("tampered-" + tamper.__name__, tamper)
                self.assertEqual(len(suppressed), 2)
                for pair in suppressed:
                    self.assertEqual(pair["status"], "suppressed")
                    self.assertEqual(pair["pairs"], [])
                    self.assertTrue(any(reason.startswith("Fixed harness") and field in reason
                                        for reason in pair["reasons"]), pair["reasons"])

    def test_assembly_requires_the_same_original_variant_and_normalized_harness_files(self):
        main = self.package("main", "a" * 40)

        def rename(definition):
            for task in definition["tasks"]:
                task["variant"] = "cli-generation-v2"
        renamed = self.package("renamed", "b" * 40, change=rename, opt_level=1)
        with self.assertRaisesRegex(SchemaError, "original variant identities must match"):
            assemble(self.root / "rejected-renamed", {"main": main, "candidate": renamed})

        # `{suite_dir}/./validate.py` names the packaged validator too.
        def dotted(definition):
            for task in definition["tasks"]:
                task["validation_command"][2] = "{suite_dir}/./validate.py"
        dotted_main = self.package("dotted-main", "a" * 40, change=dotted)
        dotted_candidate = self.package("dotted-candidate", "b" * 40, change=dotted)
        weakened = self.package("dotted-weakened", "b" * 40, change=dotted, validator_suffix="\n# weakened\n")
        assemble(self.root / "dotted-paired", {"main": dotted_main, "candidate": dotted_candidate})
        with self.assertRaisesRegex(SchemaError, "identical task commands, validators"):
            assemble(self.root / "rejected-dotted", {"main": dotted_main, "candidate": weakened})

        # So does `{suite_dir}//validate.py`, with repeated separators.
        def doubled(definition):
            for task in definition["tasks"]:
                task["validation_command"][2] = "{suite_dir}//validate.py"
        doubled_main = self.package("doubled-main", "a" * 40, change=doubled)
        doubled_weakened = self.package("doubled-weakened", "b" * 40, change=doubled,
                                        validator_suffix="\n# weakened\n")
        with self.assertRaisesRegex(SchemaError, "identical task commands, validators"):
            assemble(self.root / "rejected-doubled", {"main": doubled_main, "candidate": doubled_weakened})

        for name, reference in (("escaped", "{suite_dir}/../validate.py"),
                                ("doubled-escaped", "{suite_dir}//../validate.py")):
            def escape(definition):
                for task in definition["tasks"]:
                    task["validation_command"][2] = reference
            escaped = self.package(name, "a" * 40, change=escape)
            with self.subTest(reference=reference):
                with self.assertRaisesRegex(SchemaError, "escapes its package"):
                    assemble(self.root / ("rejected-" + name), {"main": escaped, "candidate": escaped})


if __name__ == "__main__":
    unittest.main()
