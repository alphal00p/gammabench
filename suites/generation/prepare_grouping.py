#!/usr/bin/env python3
"""Build FeynKit numerator-grouping adapters and emit a runnable paired suite.

The grouped contract measures ``BuiltDiagramSet::group`` through FeynKit's staged
public API, which the historical ``tools.lock.json`` GammaLoop pin predates. Its
GammaLoop revisions are therefore pinned separately in
``grouping.tools.lock.json``: one source binding per variant label. Each variant
gets its own independent Cargo package, with dependencies pointing into that
read-only checkout and with the checkout's own ``Cargo.lock`` and
``[patch]`` tables, so a variant compiles against exactly the dependency graph
its revision declares. Engine checkouts are never patched.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tomllib

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "src"))
from gammabench.sources import verify_tools  # noqa: E402

CONTRACT = "numerator-grouped-full-diagrams-v1"
SUITE_ID = "generation-grouping"
PACKAGE = "gammabench-generation-grouping"
LOCK = HERE / "grouping.tools.lock.json"
FIXTURES = HERE / "fixtures" / "grouping"
DRIVER = HERE / "drivers" / "grouping"
DEFAULT_VARIANTS = ("base=gammaloop-base", "candidate=gammaloop-candidate")
LABEL = re.compile(r"^[a-z][a-z0-9-]*$")
GROUPING_MODES = {"up_to_scalar", "up_to_sign", "identical"}
VETOES = {"none", "all", "massive", "massless"}
DESCRIPTION = ("Numerator grouping of a freshly generated, ungrouped full-numerator FeynKit cross-section "
               "diagram set through the staged public API (BuiltDiagramSet::group): integer parameter-point "
               "prescreening, exact sample comparison and group collapse with ratio/overall-factor provenance.")
INCLUDED = [
    "BuiltDiagramSet::group on the complete built set: comparison-frame preparation, sample numerators, "
    "parameter-point prescreening, exact scalar comparison, collapse and group provenance validation",
]
EXCLUDED = [
    "Model construction, request parsing/validation and run setup",
    "Request::generate, route, select and numerator construction (reported separately as generation_ns)",
    "Observation, drop, qualification dump, group-factor evaluation and post-clock validation",
]
HELPERS = ("prepare_grouping.py", "validate_grouping.py")
BUILD_COMMANDS: list[dict] = []


def read(path):
    return json.loads(Path(path).read_text())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def parse_variants(values):
    variants = {}
    for value in values:
        label, sep, tool = value.partition("=")
        if not sep or not LABEL.fullmatch(label) or not tool:
            raise ValueError(f"Variant must be LABEL=TOOL with a lowercase label: {value!r}")
        if label in variants:
            raise ValueError(f"Duplicate variant label {label}")
        variants[label] = tool
    if not variants:
        raise ValueError("At least one variant is required")
    if len(set(variants.values())) != len(variants):
        raise ValueError("Each variant must bind a distinct source pin")
    return variants


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def validate_case(case, case_id):
    """Reject incomplete or uncertifiable workload definitions before any build."""
    _require(isinstance(case, dict), f"{case_id}: case must be an object")
    _require(case.get("name") == case_id, f"{case_id}: name must match the fixture file")
    _require(case.get("kind") == "cross_section", f"{case_id}: only cross sections are declared")
    _require(isinstance(case.get("process"), str) and "[" in case["process"], f"{case_id}: process needs a loop count")
    model = case.get("model")
    _require(isinstance(model, dict) and model.get("builtin") == "standard_model"
             and set(model) == {"builtin", "massless_particles"}
             and isinstance(model.get("massless_particles"), list)
             and all(isinstance(name, str) and name for name in model["massless_particles"]),
             f"{case_id}: model must be the embedded standard_model with explicit massless particles")
    topology = case.get("topology")
    _require(isinstance(topology, dict) and set(topology) == {"self_loops", "zero_flow_edges", "self_energies", "tadpoles", "snails"},
             f"{case_id}: topology must declare every veto explicitly")
    _require(all(isinstance(topology[key], bool) for key in ("self_loops", "zero_flow_edges"))
             and all(topology[key] in VETOES for key in ("self_energies", "tadpoles", "snails")),
             f"{case_id}: invalid topology value")
    cuts = case.get("cuts")
    _require(isinstance(cuts, dict) and set(cuts) == {"blobs", "spectators", "sewn_tadpoles", "symmetrize_left_right"},
             f"{case_id}: cuts must be explicit")
    for key in ("blobs", "spectators"):
        value = cuts[key]
        _require(isinstance(value, list) and len(value) == 2 and all(type(item) is int and item >= 0 for item in value)
                 and value[0] <= value[1], f"{case_id}: cuts.{key} must be [min, max]")
    _require(isinstance(case.get("naming_prefix"), str) and case["naming_prefix"], f"{case_id}: named output is required")
    grouping = case.get("grouping")
    fields = {"mode", "numerical_sample_seed", "number_of_numerical_samples", "differentiate_particle_masses_only",
              "fully_numerical_substitution", "check_canonical_numerator", "symmetric_polarizations",
              "identify_equal_denominators"}
    _require(isinstance(grouping, dict) and set(grouping) == fields, f"{case_id}: grouping options must be complete")
    _require(grouping["mode"] in GROUPING_MODES, f"{case_id}: unsupported grouping mode")
    samples = grouping["number_of_numerical_samples"]
    _require(type(samples) is int and samples >= (2 if grouping["mode"] == "up_to_scalar" else 1),
             f"{case_id}: grouping samples cannot certify the requested relation")
    _require(type(grouping["numerical_sample_seed"]) is int and 0 <= grouping["numerical_sample_seed"] < 2**16,
             f"{case_id}: sample seed must be a u16")
    _require(all(isinstance(grouping[key], bool) for key in fields - {"mode", "numerical_sample_seed", "number_of_numerical_samples"}),
             f"{case_id}: grouping flags must be booleans")
    expected = case.get("expected")
    _require(isinstance(expected, dict), f"{case_id}: certified expected output is required")
    for key in ("ungrouped_count", "group_count", "member_count"):
        _require(type(expected.get(key)) is int and expected[key] > 0, f"{case_id}: expected.{key} must be positive")
    histogram = expected.get("group_size_histogram")
    _require(isinstance(histogram, dict) and histogram
             and all(key.isdigit() and int(key) > 0 and type(value) is int and value > 0 for key, value in histogram.items()),
             f"{case_id}: expected.group_size_histogram must map sizes to counts")
    _require(sum(histogram.values()) == expected["group_count"], f"{case_id}: histogram does not sum to group_count")
    _require(sum(int(size) * count for size, count in histogram.items()) == expected["member_count"],
             f"{case_id}: histogram does not sum to member_count")
    for key in ("zero_numerators_removed_by_grouping", "cancelled_member_count"):
        _require(type(expected.get(key)) is int and expected[key] >= 0, f"{case_id}: expected.{key} must be a count")
    _require(expected["member_count"] + expected["zero_numerators_removed_by_grouping"] + expected["cancelled_member_count"]
             == expected["ungrouped_count"], f"{case_id}: members, zeros and cancelled members must account for every ungrouped diagram")
    _require(isinstance(expected.get("grouping_sha256"), str) and re.fullmatch(r"[0-9a-f]{64}", expected["grouping_sha256"]),
             f"{case_id}: expected.grouping_sha256 must certify the exact groups and factors")
    for key in ("model_fingerprint", "structural_inventory_sha256"):
        _require(isinstance(expected.get(key), str) and re.fullmatch(r"[0-9a-f]{64}", expected[key]),
                 f"{case_id}: expected.{key} must certify the ungrouped input")
    _require(isinstance(expected.get("evaluated_ratios"), dict), f"{case_id}: expected.evaluated_ratios is required")
    for key, count in (("evaluated_master_factors", "group_count"), ("evaluated_member_factors", "member_count")):
        _require(isinstance(expected.get(key), dict) and len(expected[key]) == expected[count],
                 f"{case_id}: expected.{key} must certify one value for each of the {count}")
    timeout = case.get("timeout_seconds")
    _require(isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0,
             f"{case_id}: timeout_seconds must be positive")
    return case


def load_cases(root, selected=None):
    available = sorted(path.stem for path in (root / "cases").glob("*.json"))
    chosen = selected or available
    unknown = sorted(set(chosen) - set(available))
    if unknown:
        raise ValueError(f"Unknown grouping cases: {unknown}")
    return {case_id: validate_case(read(root / "cases" / (case_id + ".json")), case_id) for case_id in sorted(set(chosen))}


def check_bindings(bindings, lock, tool_ids):
    for name in tool_ids:
        if name not in lock:
            raise ValueError(f"{name} is not declared in the grouping tools lock")
        if name not in bindings:
            raise ValueError(f"{name} has no resolved source binding")
        binding, declared = bindings[name], lock[name]
        if declared.get("kind") != "git":
            raise ValueError(f"{name} must be a Git source pin")
        if any(binding.get(field) != declared.get(field) for field in ("kind", "url", "revision")):
            raise ValueError(f"Resolved {name} source does not match tools-lock declaration")
        if binding.get("resolved_revision") != declared["revision"]:
            raise ValueError(f"Actual {name} Git revision differs from its declared source pin")
        if binding.get("dirty"):
            raise ValueError("Grouping preparation requires clean immutable tool sources")


def _toml_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value)
    if isinstance(value, str):
        return json.dumps(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{key} = {_toml_value(item)}" for key, item in value.items()) + " }"
    raise ValueError(f"Unsupported Cargo manifest value: {value!r}")


def _absolute(spec, root):
    spec = dict(spec) if isinstance(spec, dict) else {"version": spec}
    if "path" in spec:
        spec["path"] = str((root / spec["path"]).resolve())
    return spec


def cargo_manifest(gammaloop):
    """An independent package using the checkout's crates, dependency pins and patches."""
    workspace = tomllib.loads((gammaloop / "Cargo.toml").read_text())
    shared = workspace.get("workspace", {}).get("dependencies", {})
    if "symbolica" not in shared:
        raise ValueError("GammaLoop workspace does not declare its Symbolica dependency")
    dependencies = {
        "feynkit-generator": {"path": str(gammaloop / "crates/feynkit-generator")},
        "feynkit-graph": {"path": str(gammaloop / "crates/feynkit-graph")},
        "feynkit-model": {"path": str(gammaloop / "crates/feynkit-model")},
        "serde": {"version": "1", "features": ["derive"]},
        "serde_json": "1",
        "symbolica": _absolute(shared["symbolica"], gammaloop),
    }
    for name in ("feynkit-generator", "feynkit-graph", "feynkit-model"):
        if not (gammaloop / "crates" / name / "Cargo.toml").is_file():
            raise ValueError(f"GammaLoop checkout lacks crates/{name}; the grouped contract needs the staged FeynKit API")
    text = f'[package]\nname = "{PACKAGE}"\nversion = "0.1.0"\nedition = "2024"\npublish = false\n\n'
    text += "# Never join an enclosing workspace.\n[workspace]\n\n[dependencies]\n"
    text += "\n".join(f"{name} = {_toml_value(value)}" for name, value in dependencies.items())
    for registry, patches in sorted(workspace.get("patch", {}).items()):
        text += f"\n\n[patch.{json.dumps(registry) if not registry.replace('-', '').isalnum() else registry}]\n"
        text += "\n".join(f"{name} = {_toml_value(_absolute(spec, gammaloop))}" for name, spec in patches.items())
    return text + '\n\n[profile.release]\nopt-level = 3\ndebug = 1\nlto = "thin"\ncodegen-units = 1\n'


def locked_source(lock_text, package):
    """The resolved source of a package in a Cargo.lock, for build provenance."""
    sources = sorted({block.get("source", "path") for block in tomllib.loads(lock_text).get("package", [])
                      if block.get("name") == package})
    return sources


def locked_packages(lock_text):
    """The identity of every package in a Cargo.lock: name, version, source and checksum."""
    return {(block["name"], block["version"], block.get("source"), block.get("checksum"))
            for block in tomllib.loads(lock_text).get("package", [])}


def check_locked_dependencies(seed_text, built_text):
    """Require the built dependency graph to be a subset of the checkout's own lock.

    Cargo rewrites the seeded lock on the first build: it adds the adapter and drops
    packages the adapter does not reach. Any other new identity means that a version,
    source or checksum was resolved again, so the variant would no longer link what
    its GammaLoop revision pins.
    """
    seed, built = locked_packages(seed_text), locked_packages(built_text)
    adapter = (PACKAGE, "0.1.0", None, None)
    _require(adapter in built, f"Built Cargo.lock does not contain the adapter {PACKAGE}")
    added = sorted(built - seed - {adapter}, key=str)
    if added:
        pinned = {name: sorted((item[1:] for item in seed if item[0] == name), key=str) for name, *_ in added}
        raise ValueError("Built Cargo.lock differs from the checkout's Cargo.lock: " + "; ".join(
            f"{name} resolved to {tuple(identity)}, pinned {pinned[name] or 'nowhere'}" for name, *identity in added))
    return {"seed_package_count": len(seed), "resolved_package_count": len(built) - 1,
            "unused_seed_package_count": len(seed - built)}


def suite_definition(output, cases, variants, lock, tools, plan, threads):
    """The runnable suite; every variant measures the same cases and contract."""
    tasks = []
    for case_id, case in sorted(cases.items()):
        case_file = f"fixtures/grouping/cases/{case_id}.json"
        expected = case["expected"]
        for label in variants:
            source_id, driver_id = "gammaloop-" + label, "driver-" + label
            inputs = {"case.json": case_file,
                      "adapter.Cargo.lock": f"drivers/{label}/Cargo.lock",
                      "adapter-build-receipt.json": "build-receipt.json",
                      "adapter-cargo-metadata.json": f"drivers/{label}/cargo-metadata.json"}
            tasks.append({
                "id": f"feynkit-{label}-{case_id}", "case": case_id, "engine": "feynkit", "variant": label,
                "contract": CONTRACT, "argv": ["{tool:" + driver_id + "}", case_id, "grouped"],
                "tool_ids": [source_id, driver_id], "inputs": inputs, "workload_inputs": ["case.json"],
                "environment": {"BENCH_CASE_FILE": "{input:case.json}", "BENCH_THREADS": str(threads),
                                "RAYON_NUM_THREADS": str(threads), "RUST_LOG": "off"},
                "expected": {"status": "ok", "output_contract": CONTRACT,
                             "model_fingerprint": expected["model_fingerprint"],
                             "ungrouped_count": expected["ungrouped_count"],
                             "group_count": expected["group_count"], "member_count": expected["member_count"],
                             "group_size_histogram": expected["group_size_histogram"]},
                "validation_command": ["{python}", "{suite_dir}/validate_grouping.py", "--binary", "{tool:" + driver_id + "}",
                                       "--case", case_id],
                "validation_equivalence_fields": ["canonical_sha256"],
                "timeout_seconds": case["timeout_seconds"],
            })
    suite_tools = {}
    for label, tool in variants.items():
        suite_tools["gammaloop-" + label] = {key: value for key, value in lock[tool].items()}
        suite_tools["driver-" + label] = tools[label]
    return {"schema_version": 1, "id": SUITE_ID, "description": DESCRIPTION,
            "contracts": {CONTRACT: {"description": DESCRIPTION, "included": INCLUDED, "excluded": EXCLUDED}},
            "metrics": {
                "grouping_ns": {"unit": "ns", "direction": "lower", "result_field": "grouping_ns",
                                "scope": "BuiltDiagramSet::group on the freshly built ungrouped set (contract completion)"},
                "generation_ns": {"unit": "ns", "direction": "lower", "result_field": "generation_ns",
                                  "scope": "Request::generate -> route -> select -> numerators, before grouping; not part of the grouped completion clock"},
            },
            "tools": suite_tools, "tasks": tasks, "unsupported": [], "preparation": plan}


def run(argv, cwd, log):
    BUILD_COMMANDS.append({"argv": argv, "cwd": str(cwd), "log": str(log)})
    with log.open("w") as output:
        completed = subprocess.run(argv, cwd=cwd, stdout=output, stderr=subprocess.STDOUT)
    if completed.returncode:
        raise RuntimeError(f"Build failed ({completed.returncode}); see {log}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--resolved-tools", required=True, type=Path)
    parser.add_argument("--tools-lock", type=Path, default=LOCK)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--variants", nargs="+", default=list(DEFAULT_VARIANTS),
                        help="LABEL=TOOL pairs; TOOL names a Git pin in the grouping tools lock")
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--threads", type=int, default=1, help="FeynKit Run threads (recorded in each task)")
    parser.add_argument("--jobs", type=int, default=8)
    parser.add_argument("--offline", action="store_true", help="Pass --offline to Cargo (use the local registry/git cache)")
    parser.add_argument("--build", action="store_true", help="Run builds; without it, emit the source/build plan only")
    args = parser.parse_args(argv)
    if args.threads < 1:
        parser.error("--threads must be positive")
    try:
        variants = parse_variants(args.variants)
    except ValueError as error:
        parser.error(str(error))
    bindings = read(args.resolved_tools)
    bindings = bindings.get("tools", bindings)
    lock = read(args.tools_lock)["tools"]
    check_bindings(bindings, lock, list(variants.values()))
    cases = load_cases(FIXTURES, args.cases)
    used = {name: bindings[name] for name in variants.values()}
    verify_tools(used)
    roots = {label: Path(bindings[tool]["source_path"]).resolve() for label, tool in variants.items()}
    manifests = {label: cargo_manifest(root) for label, root in roots.items()}
    output = args.output.absolute()
    output.mkdir(parents=True, exist_ok=False)
    shutil.copytree(FIXTURES, output / "fixtures" / "grouping")
    shutil.copyfile(HERE / "validate_grouping.py", output / "validate_grouping.py")
    for label, root in roots.items():
        driver = output / "drivers" / label
        # Fresh modification times: Cargo's build cache outlives the output directory, and would
        # otherwise take an adapter built earlier at the same path for this source.
        shutil.copytree(DRIVER, driver, copy_function=shutil.copyfile)
        (driver / "Cargo.toml").write_text(manifests[label])
        shutil.copyfile(root / "Cargo.lock", driver / "Cargo.lock")
    plan = {"schema_version": 1, "contract": CONTRACT, "variants": variants, "threads": args.threads,
            "adapter_sha256": {str(path.relative_to(HERE)): sha(path) for path in sorted(DRIVER.rglob("*")) if path.is_file()},
            "case_sha256": {case_id: sha(FIXTURES / "cases" / (case_id + ".json")) for case_id in cases},
            "helper_sha256": {name: sha(HERE / name) for name in HELPERS},
            "resolved_tools": used,
            "cargo_manifest_sha256": {label: sha(output / "drivers" / label / "Cargo.toml") for label in variants},
            "seed_cargo_lock_sha256": {label: sha(roots[label] / "Cargo.lock") for label in variants},
            "built": args.build}
    (output / "preparation.json").write_text(json.dumps(plan, indent=2) + "\n")
    if not args.build:
        print(json.dumps({"status": "prepared-build-plan", "output": str(output), "variants": variants,
                          "cases": sorted(cases), "next": "Rerun with --build into a new output directory"}))
        return
    tools, receipts = {}, {}
    for label in variants:
        driver = output / "drivers" / label
        # An explicit target directory takes precedence over an exported CARGO_TARGET_DIR.
        target = driver / "target"
        cargo = (["cargo", "build", "--release", f"-j{args.jobs}", "--target-dir", str(target)]
                 + (["--offline"] if args.offline else []))
        run(cargo, driver, output / f"cargo-build-{label}.log")
        lock_text = (driver / "Cargo.lock").read_text()
        dependencies = check_locked_dependencies((roots[label] / "Cargo.lock").read_text(), lock_text)
        binary = target / "release" / PACKAGE
        metadata = driver / "cargo-metadata.json"
        with metadata.open("w") as stream:
            subprocess.run(["cargo", "metadata", "--locked", "--format-version", "1"] + (["--offline"] if args.offline else []),
                           cwd=driver, stdout=stream, check=True)
        receipts[label] = {"binary_sha256": sha(binary), "cargo_lock_sha256": sha(driver / "Cargo.lock"),
                           "cargo_metadata_sha256": sha(metadata), "locked_dependencies": dependencies,
                           "symbolica_source": locked_source(lock_text, "symbolica")}
        tools[label] = {"kind": "executable", "path": str(binary), "sha256": receipts[label]["binary_sha256"],
                        "version": f"gammabench FeynKit grouping adapter v1 ({variants[label]})"}
    verify_tools(used)
    if any(sha(HERE / name) != plan["helper_sha256"][name] for name in HELPERS):
        raise ValueError("Grouping preparation helpers changed during the build")
    toolchain = {}
    for executable in ("rustc", "cargo"):
        if shutil.which(executable):
            completed = subprocess.run([executable, "--version"], capture_output=True, text=True, check=True)
            toolchain[executable] = completed.stdout.splitlines()[0]
    plan.update(build_commands=BUILD_COMMANDS, toolchain=toolchain, variant_receipts=receipts)
    (output / "build-receipt.json").write_text(json.dumps(plan, indent=2) + "\n")
    (output / "preparation.json").write_text(json.dumps(plan, indent=2) + "\n")
    suite = suite_definition(output, cases, variants, lock, tools, plan, args.threads)
    (output / "suite.json").write_text(json.dumps(suite, indent=2) + "\n")
    print(json.dumps({"status": "built", "suite": str(output / "suite.json"), "tasks": len(suite["tasks"])}))


if __name__ == "__main__":
    main()
