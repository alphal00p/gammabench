"""Untimed qualification of one numerator-family evaluator generation case.

The measured task is the bare `gammaloop` generation CLI process. This
validator repeats that generation outside every clock, in its own work
directory, then evaluates the generated integrand with `inspect` at the case's
fixed x-space points for every evaluator method the card builds. Each value
(integrand times parameterization Jacobian, as displayed by `inspect`) must be
finite, nonzero and agree with the frozen reference within the case tolerance.

RESULT carries a canonical witness, identical for every revision that passes:
the SHA-256 of the case's reference entry, the generated graph names, the
checked evaluator methods and point count. Observed values and deviations are
diagnostics only. Any disagreement exits with status 1, so no timing ratio is
qualified for that revision.

Python standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import shlex
import subprocess
import sys

METHODS = ("SingleParametric", "Iterative", "Summed", "SummedFunctionMap")
CASE_KEYS = {"card", "process", "integrand", "graphs", "continuous_dimension", "discrete_dim",
             "evaluator_methods", "tolerance", "points"}


def fail(message: str) -> None:
    print(f"numerator-family validation failed: {message}", file=sys.stderr)
    raise SystemExit(1)


def canonical_sha256(value) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def finite_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def check_reference(reference: dict, *, recording: bool = False) -> None:
    """Reject a malformed reference before any GammaLoop process runs."""
    if reference.get("schema_version") != 1 or not isinstance(reference.get("cases"), dict):
        fail("reference requires schema_version 1 and a cases object")
    if not reference["cases"]:
        fail("reference declares no cases")
    for case_id, case in reference["cases"].items():
        if not isinstance(case, dict) or set(case) != CASE_KEYS:
            fail(f"{case_id}: reference keys must be exactly {sorted(CASE_KEYS)}")
        for key in ("card", "process", "integrand"):
            if not isinstance(case[key], str) or not case[key] or any(c.isspace() for c in case[key]):
                fail(f"{case_id}: {key} must be a nonempty token")
        graphs = case["graphs"]
        if (not isinstance(graphs, list) or not graphs or len(set(graphs)) != len(graphs)
                or any(not isinstance(name, str) or not name for name in graphs)):
            fail(f"{case_id}: graphs must be distinct names")
        dimension = case["continuous_dimension"]
        if type(dimension) is not int or dimension < 1:
            fail(f"{case_id}: continuous_dimension must be a positive integer")
        if not isinstance(case["discrete_dim"], list) or any(
                type(value) is not int or value < 0 for value in case["discrete_dim"]):
            fail(f"{case_id}: discrete_dim must list nonnegative integers")
        methods = case["evaluator_methods"]
        if (not isinstance(methods, list) or not methods or methods[0] != "SingleParametric"
                or len(set(methods)) != len(methods) or any(m not in METHODS for m in methods)):
            fail(f"{case_id}: evaluator_methods must start with SingleParametric and name known methods")
        tolerance = case["tolerance"]
        if (not isinstance(tolerance, dict) or set(tolerance) != {"relative", "absolute"}
                or any(not finite_number(v) or v < 0 for v in tolerance.values())
                or not 0 < tolerance["relative"] <= 1e-6):
            fail(f"{case_id}: tolerance must give relative in (0, 1e-6] and a nonnegative absolute bound")
        points = case["points"]
        if not isinstance(points, list) or len(points) < 2:
            fail(f"{case_id}: at least two fixed points are required")
        coordinates = []
        for point in points:
            if not isinstance(point, dict) or set(point) != {"x", "value"}:
                fail(f"{case_id}: every point needs exactly x and value")
            x = point["x"]
            if (not isinstance(x, list) or len(x) != dimension
                    or any(not finite_number(v) or not 0 < v < 1 for v in x)):
                fail(f"{case_id}: x must have {dimension} coordinates inside (0, 1)")
            coordinates.append(tuple(x))
            value = point["value"]
            if recording and value is None:
                continue
            if (not isinstance(value, list) or len(value) != 2
                    or any(not finite_number(v) for v in value) or math.hypot(*value) == 0):
                fail(f"{case_id}: every reference value must be a finite nonzero [re, im]")
        if len(set(coordinates)) != len(coordinates):
            fail(f"{case_id}: fixed points must be distinct")


def run(command: list[str], log: Path, cwd: Path) -> None:
    with log.open("w") as stream:
        status = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL, stdout=stream,
                                stderr=subprocess.STDOUT).returncode
    if status:
        tail = log.read_text(errors="replace").splitlines()[-20:]
        print("\n".join(tail), file=sys.stderr)
        fail(f"{shlex.join(command)} exited with status {status} (log: {log})")


def generated_graphs(state: Path) -> list[str]:
    summaries = sorted(state.rglob("generation_summary.json"))
    if len(summaries) != 1:
        fail(f"fresh generation must save exactly one generation summary, found {len(summaries)}")
    reports = json.loads(summaries[0].read_text())["reports"]
    names = []
    for report in reports:
        count = report["stats"]["evaluator_count"]
        if type(count) is not int or count <= 0:
            fail(f"graph {report['graph_name']} built no evaluators")
        names.append(report["graph_name"])
    return names


def inspected_value(path: Path) -> list[float]:
    """The displayed x-space value: integrand result times parameterization Jacobian."""
    evaluation = json.loads(path.read_text())["evaluation"]
    result = evaluation["integrand_result"]
    jacobian = evaluation["parameterization_jacobian"]
    if isinstance(result, dict):
        if set(result) != {"re", "im"}:
            fail(f"{path.name}: unexpected inspect output structure")
        result = [result["re"], result["im"]]
    if not isinstance(result, list) or len(result) != 2 or not finite_number(jacobian):
        fail(f"{path.name}: unexpected inspect output structure")
    # Check every raw component before scaling: JSON booleans, strings and
    # non-finite values must not turn into numbers by multiplication.
    if any(not finite_number(component) for component in result):
        fail(f"{path.name}: integrand components must be finite JSON numbers")
    value = [component * jacobian for component in result]
    if any(not finite_number(v) for v in value) or math.hypot(*value) == 0:
        fail(f"{path.name}: integrand value must be finite and nonzero")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--self-check", metavar="REFERENCE", type=Path,
                        help="only check the reference file structure")
    parser.add_argument("--gammaloop", type=Path)
    parser.add_argument("--case")
    parser.add_argument("--reference", type=Path)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--record", metavar="OUTPUT", type=Path,
                        help="write the observed SingleParametric values instead of comparing (reference curation only)")
    arguments = parser.parse_args()
    if arguments.self_check is not None:
        check_reference(json.loads(arguments.self_check.read_text()))
        print("reference ok")
        return
    if None in (arguments.gammaloop, arguments.case, arguments.reference, arguments.work_dir):
        parser.error("--gammaloop, --case, --reference and --work-dir are required")
    reference = json.loads(arguments.reference.read_text())
    check_reference(reference, recording=arguments.record is not None)
    if arguments.case not in reference["cases"]:
        fail(f"unknown case {arguments.case!r}")
    case = reference["cases"][arguments.case]
    work = arguments.work_dir.resolve()
    card = work / case["card"]
    if not card.is_file():
        fail(f"missing run card {card.name}")
    gammaloop = str(arguments.gammaloop)

    # Fresh generation, exactly as the measured command, outside every clock.
    state = work / "validation-state"
    run([gammaloop, "--clean-state", "-s", str(state), str(card)], work / "generation.log", work)
    graphs = generated_graphs(state)
    if sorted(graphs) != sorted(case["graphs"]):
        fail(f"generated graphs {sorted(graphs)} differ from {sorted(case['graphs'])}")

    outputs = work / "inspect"
    outputs.mkdir()
    selector = ("-d " + " ".join(map(str, case["discrete_dim"]))) if case["discrete_dim"] else ""
    commands = []
    for method in case["evaluator_methods"]:
        commands.append(f"set process -p {case['process']} -i {case['integrand']} "
                        f"kv general.evaluator_method={method}")
        for index, point in enumerate(case["points"]):
            coordinates = " ".join(format(v, ".17g") for v in point["x"])
            commands.append(f"inspect -p {case['process']} -i {case['integrand']} -x {coordinates} {selector} "
                            f"--json-output {shlex.quote(str(outputs / f'{method}-{index}.json'))}")
    commands.append("quit --no-save-state")
    inspect_card = work / "inspect.toml"
    inspect_card.write_text("commands = " + json.dumps(commands) + "\n")
    run([gammaloop, "--read-only-state", "-n", "-s", str(state), str(inspect_card)], work / "inspect.log", work)

    # Exactly the requested evaluations: no missing, extra or nested outputs.
    expected = {f"{method}-{index}.json" for method in case["evaluator_methods"]
                for index in range(len(case["points"]))}
    found = {path.name for path in outputs.iterdir()}
    if found != expected or any(not (outputs / name).is_file() or (outputs / name).is_symlink() for name in found):
        fail(f"inspect outputs must be exactly {sorted(expected)}; "
             f"missing {sorted(expected - found)}, unexpected {sorted(found - expected)}")
    observed = {method: [inspected_value(outputs / f"{method}-{index}.json")
                         for index in range(len(case["points"]))]
                for method in case["evaluator_methods"]}
    if arguments.record is not None:
        recorded = json.loads(json.dumps(case))
        for point, value in zip(recorded["points"], observed["SingleParametric"]):
            point["value"] = value
        arguments.record.write_text(json.dumps({arguments.case: recorded}, indent=2) + "\n")
        print(f"recorded {arguments.case} values to {arguments.record}", file=sys.stderr)

    tolerance = case["tolerance"]
    worst = 0.0
    failures = []
    for method, values in observed.items():
        for index, (point, value) in enumerate(zip(case["points"], values)):
            expected = point["value"] if point["value"] is not None else observed["SingleParametric"][index]
            for label, got, want in zip(("re", "im"), value, expected):
                if not math.isclose(got, want, rel_tol=tolerance["relative"], abs_tol=tolerance["absolute"]):
                    failures.append(f"{method} point {index} {label}: {got!r} != reference {want!r}")
            scale = math.hypot(*expected)
            worst = max(worst, math.hypot(value[0] - expected[0], value[1] - expected[1]) / scale)
    if failures:
        fail("values disagree with the reference within the declared tolerance:\n  " + "\n  ".join(failures))
    print("RESULT " + json.dumps({
        "case": arguments.case,
        "reference_sha256": canonical_sha256(case),
        "graphs": sorted(graphs),
        "evaluator_methods": case["evaluator_methods"],
        "points": len(case["points"]),
        "tolerance": tolerance,
        "qualified": arguments.record is None,
        "max_relative_deviation": worst,
        "values": observed,
    }, sort_keys=True, allow_nan=False))


if __name__ == "__main__":
    main()
