#!/usr/bin/env python3
"""Qualify numerator-grouped output outside every benchmark clock.

The adapter's ``grouped-dump`` mode writes the model fingerprint, the structural
inventory of the ungrouped set (name, structural id and labelled graph of every
diagram, captured before grouping) and the complete group provenance: every
master, every member's source identity, its canonical ratio to the master
numerator, its canonical numerator-independent overall factor, and all factors
reduced exactly and evaluated at the model's own parameter point. This script
checks that provenance for internal consistency and against the inventory,
recomputes counts and the group-size histogram from the members themselves,
accounts for every ungrouped diagram as a member, an exact zero numerator or a
member of a group removed as vanishing, and compares the model, the inventory,
the canonical groups and every evaluated ratio, member factor and master factor
with the case's certified expectation. Counts alone never qualify a run: the
emitted ``canonical_sha256`` covers the model fingerprint, the structural
inventory, the exact master/member partition and all canonical, reduced and
evaluated factors.
"""
from __future__ import annotations

import argparse
from fractions import Fraction
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys

CONTRACT = "numerator-grouped-full-diagrams-v1"
RELATIVE_TOLERANCE = 1e-9
# Evaluated factors enter the digest rounded to this many digits, so that the last
# bits of a floating-point evaluation do not.
DIGEST_DIGITS = 10
RATIONAL = re.compile(r"-?[0-9]+(/[0-9]+)?")


class QualificationError(ValueError):
    """Grouped output does not satisfy the certified contract."""


def _require(condition, message):
    if not condition:
        raise QualificationError(message)


def invoke(argv, case_file):
    """Run the adapter on exactly ``case_file``, whatever BENCH_CASE_FILE the caller exports."""
    completed = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                               env={**os.environ, "BENCH_CASE_FILE": str(case_file)})
    if completed.returncode:
        raise RuntimeError(f"Validation child failed ({completed.returncode}): {completed.stderr[-4000:]}")
    results = [json.loads(line[7:]) for line in completed.stdout.splitlines() if line.startswith("RESULT ")]
    if len(results) != 1:
        raise ValueError("Exactly one RESULT is required from the adapter")
    return results[0]


def _complex(value, where):
    _require(isinstance(value, list) and len(value) == 2
             and all(isinstance(part, (int, float)) and not isinstance(part, bool) and math.isfinite(part) for part in value),
             f"{where} did not evaluate to a finite number at the model point: {value!r}")
    return complex(value[0], value[1])


def _close(left, right):
    return abs(left - right) <= RELATIVE_TOLERANCE * max(abs(left), abs(right), 1e-300)


def _factor(value, reduced, where):
    """An evaluated factor, checked against its exact reduction when that is a plain rational."""
    number = _complex(value, where)
    _require(isinstance(reduced, str) and reduced, f"{where} lacks an exact reduced value")
    if RATIONAL.fullmatch(reduced):
        _require(_close(number, float(Fraction(reduced))), f"{where} evaluated to {number}, but is exactly {reduced}")
    return number


def _quantized(value):
    """Fixed-precision decimal parts, relative to the magnitude of the complex value."""
    scale = max(abs(value[0]), abs(value[1]))
    if scale == 0:
        return ["0", "0"]
    decimals = DIGEST_DIGITS - 1 - math.floor(math.log10(scale))
    return [f"{round(part, decimals) + 0.0:.{DIGEST_DIGITS}g}" for part in value]


def _sha256(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(encoded.encode()).hexdigest()


def _check_structure(structure, where):
    _require(isinstance(structure, dict) and set(structure) == {"interactions", "edges"}, f"{where} lacks its structure")
    vertices = {vertex for vertex, _ in structure["interactions"]}
    _require(vertices and len(vertices) == len(structure["interactions"]), f"{where} has missing or repeated vertices")
    _require(isinstance(structure["edges"], list) and structure["edges"], f"{where} has no edges")
    for tail, head, particle, leg in structure["edges"]:
        _require({tail, head} - {None} and {tail, head} - {None} <= vertices, f"{where} has an edge outside its vertices")
        _require(isinstance(particle, str) and particle, f"{where} has an edge without a particle")
        _require(leg is not None or None not in (tail, head), f"{where} has an unlabelled external edge")


def structural_inventory(dump):
    """The ungrouped diagrams by name, with unique structural identities."""
    entries = dump.get("ungrouped")
    _require(isinstance(entries, list) and entries, "no ungrouped structural inventory was emitted")
    inventory, sources, ids = {}, set(), set()
    for entry in entries:
        name = entry.get("name")
        _require(isinstance(name, str) and name and name not in inventory, "ungrouped diagram names must be distinct and nonempty")
        _require(type(entry.get("source_diagram")) is int and entry["source_diagram"] not in sources,
                 f"ungrouped {name} has a missing or repeated source index")
        _require(isinstance(entry.get("source_id"), str) and re.fullmatch(r"[0-9a-f]{32}", entry["source_id"]),
                 f"ungrouped {name} lacks a structural source_id")
        _require(entry["source_id"] not in ids, f"ungrouped {name} repeats source_id {entry['source_id']}")
        _check_structure(entry.get("structure"), f"ungrouped {name}")
        inventory[name] = entry
        sources.add(entry["source_diagram"])
        ids.add(entry["source_id"])
    return inventory


def canonical_inventory(dump):
    """An order-independent encoding of what each ungrouped name and source index stands for."""
    return sorted([entry["name"], entry["source_diagram"], entry["source_id"], sorted(entry["structure"]["interactions"]),
                   sorted(entry["structure"]["edges"], key=json.dumps)] for entry in dump["ungrouped"])


def canonical_groups(dump):
    """A deterministic, order-independent encoding of the input, the exact partition and all factors."""
    groups = []
    for group in dump["groups"]:
        members = sorted([member["name"], member["source_diagram"], member["source_id"],
                          member["ratio"], _quantized(member["ratio_value"]), member["overall_factor"],
                          member["overall_factor_reduced"], _quantized(member["overall_factor_value"])]
                         for member in group["members"])
        groups.append({"master": group["master_name"], "master_overall_factor": group["master_overall_factor"],
                       "master_overall_factor_reduced": group["master_overall_factor_reduced"],
                       "master_overall_factor_value": _quantized(group["master_overall_factor_value"]),
                       "members": members})
    groups.sort(key=lambda group: group["master"])
    return {"contract": CONTRACT, "model_fingerprint": dump["model_fingerprint"], "ungrouped": canonical_inventory(dump),
            "zero_numerator_count": str(dump["report"]["zero_numerator_count"]), "groups": groups}


def accounting(result, dump):
    """Zero numerators found by grouping and members of groups it removed as vanishing.

    After comparison FeynKit drops whole groups whose master is odd under a
    propagator-preserving loop relabelling (they integrate to zero) or whose
    ratio-weighted weight cancels exactly. Neither appears among the public groups
    nor in ``zero_numerator_count``, so their member count is certified separately.
    """
    removed = int(dump["report"]["zero_numerator_count"]) - int(result["ungrouped_zero_numerator_count"])
    members = sum(len(group["members"]) for group in dump["groups"])
    return removed, len(dump["ungrouped"]) - members - removed


def fingerprint(dump):
    return _sha256(canonical_groups(dump))


def inspect(result, dump):
    """Check a dump against itself and its timed RESULT; return the values to certify."""
    _require(result.get("status") == "ok" and result.get("output_contract") == CONTRACT, "adapter did not report the grouped contract")
    _require(dump.get("contract") == CONTRACT, "dump belongs to another contract")
    model = dump.get("model_fingerprint")
    _require(isinstance(model, str) and re.fullmatch(r"[0-9a-f]{64}", model), "dump lacks a model fingerprint")
    _require(result.get("model_fingerprint") == model, "timed RESULT model_fingerprint differs from the dump")
    report = dump.get("report", {})
    _require(report.get("completed") is True, "generation or grouping did not complete")
    groups, inventory = dump.get("groups"), structural_inventory(dump)
    _require(isinstance(groups, list) and groups, "no groups were emitted")
    masters, names, sizes = set(), set(), {}
    ratios, member_factors, master_factors = {}, {}, {}
    for index, group in enumerate(groups):
        members = group.get("members")
        _require(isinstance(members, list) and members, f"group {index} has no members")
        _require(type(group.get("master")) is int and group["master"] not in masters, f"group {index} has a duplicate master")
        masters.add(group["master"])
        master_name = group.get("master_name")
        master_members = [member for member in members if member.get("name") == master_name]
        _require(len(master_members) == 1, f"group {index} does not contain its master exactly once")
        _require(master_members[0]["ratio"] == "1", f"group {index} master ratio is not exactly one")
        combined = 0
        for member in members:
            name = member.get("name")
            _require(member.get("diagram") == group["master"], f"{name} is assigned to another master")
            _require(isinstance(name, str) and name in inventory, f"member {name!r} is not an ungrouped source diagram")
            _require(name not in names, f"{name} belongs to more than one group")
            names.add(name)
            # Grouping carries the identity of each source; the inventory was captured before it.
            for field in ("source_diagram", "source_id"):
                _require(member.get(field) == inventory[name][field],
                         f"{name} has {field} {member.get(field)!r}, but the ungrouped inventory has {inventory[name][field]!r}")
            for field in ("ratio", "overall_factor"):
                _require(isinstance(member.get(field), str) and member[field], f"{name} lacks a canonical {field}")
            ratio = _factor(member.get("ratio_value"), member["ratio"], f"{name} ratio")
            _require(ratio != 0, f"{name} has a zero ratio")
            if member["ratio"] != "1":
                ratios[name] = ratio
            member_factors[name] = _factor(member.get("overall_factor_value"), member.get("overall_factor_reduced"),
                                           f"{name} overall factor")
            combined += ratio * member_factors[name]
        # The master's factor sums its members' scalar ratios times their own factors.
        master_value = _factor(group.get("master_overall_factor_value"), group.get("master_overall_factor_reduced"),
                               f"{master_name} master factor")
        _require(isinstance(group.get("master_overall_factor"), str) and group["master_overall_factor"],
                 f"{master_name} lacks a canonical master factor")
        _require(master_value != 0 and _close(master_value, combined),
                 f"{master_name} master factor {master_value} is not the ratio-weighted member sum {combined}")
        _require(group.get("master_structure") == inventory[master_name]["structure"],
                 f"{master_name} left grouping with another structure than its ungrouped diagram")
        master_factors[master_name] = master_value
        sizes[str(len(members))] = sizes.get(str(len(members)), 0) + 1
    _require(masters == set(range(len(groups))), "group masters do not cover the collapsed diagrams exactly once")
    removed, cancelled = accounting(result, dump)
    _require(removed >= 0 and cancelled >= 0,
             "members and zero-numerator removals exceed the ungrouped diagrams")
    observed = {"ungrouped_count": len(inventory), "group_count": len(groups), "member_count": len(names),
                "group_size_histogram": dict(sorted(sizes.items(), key=lambda item: int(item[0])))}
    for field, value in observed.items():
        _require(result.get(field) == value, f"timed RESULT {field} differs from the dumped groups")
    observed.update(zero_numerators_removed_by_grouping=removed, cancelled_member_count=cancelled,
                    model_fingerprint=model, structural_inventory_sha256=_sha256(canonical_inventory(dump)))
    return observed, {"evaluated_ratios": ratios, "evaluated_master_factors": master_factors,
                      "evaluated_member_factors": member_factors}


def qualify(case, result, dump):
    """Check grouped provenance against itself, the timed RESULT and the certified case."""
    expected = case["expected"]
    _require(result.get("case") == case["name"], "RESULT belongs to another case")
    observed, evaluated = inspect(result, dump)
    for field, value in observed.items():
        _require(expected[field] == value, f"{field} {value!r} differs from the certified {expected[field]!r}")
    # Each factor is certified on its own: a sign flipped in both a master and its members
    # keeps the weighted sum, but not these values.
    for field, values in evaluated.items():
        certified, label = expected[field], field.removeprefix("evaluated_").replace("_", " ").rstrip("s")
        _require(set(certified) == set(values), f"{field} differ from the certified diagrams: "
                 f"missing {sorted(set(certified) - set(values))[:5]}, unexpected {sorted(set(values) - set(certified))[:5]}")
        for name, value in values.items():
            reference = _complex(certified[name], f"certified {label} of {name}")
            _require(_close(value, reference), f"{name} {label} {value} differs from certified {reference}")
    digest = fingerprint(dump)
    _require(digest == expected["grouping_sha256"], "canonical groups or factors differ from the certified grouping")
    values = evaluated["evaluated_ratios"].values()
    return {**observed, "canonical_sha256": digest, "non_unit_ratio_count": len(values),
            "distinct_non_unit_ratio_values": len({(round(value.real, 9), round(value.imag, 9)) for value in values}),
            "max_ratio_magnitude": max((abs(value) for value in values), default=1.0)}


def certify(result, dump):
    """Expected-output stanza for a reviewed fixture; never used during qualification."""
    observed, evaluated = inspect(result, dump)
    return {**observed, "grouping_sha256": fingerprint(dump),
            **{field: {name: [value.real, value.imag] for name, value in sorted(values.items())}
               for field, values in evaluated.items()}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--binary", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--case-file", type=Path, help="Defaults to BENCH_CASE_FILE")
    parser.add_argument("--dump", type=Path, default=Path("groups.json"))
    parser.add_argument("--certify", action="store_true",
                        help="Print the expected stanza for fixture review instead of qualifying")
    args = parser.parse_args(argv)
    case_file = args.case_file or os.environ.get("BENCH_CASE_FILE")
    if not case_file:
        parser.error("--case-file or BENCH_CASE_FILE is required")
    case_file = Path(case_file).resolve()
    case = json.loads(case_file.read_text())
    _require(case.get("name") == args.case, "case file does not match --case")
    result = invoke([args.binary, args.case, "grouped-dump", str(args.dump)], case_file)
    dump = json.loads(args.dump.read_text())
    if args.certify:
        # One line per evaluated value keeps the certificate reviewable.
        print(re.sub(r"\[\s+([^\s,]+),\s+([^\s,]+)\s+\]", r"[\1, \2]", json.dumps(certify(result, dump), indent=2)))
        return
    summary = qualify(case, result, dump)
    result["canonical_sha256"] = summary.pop("canonical_sha256")
    result["qualification"] = summary
    print("RESULT " + json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    try:
        main()
    except QualificationError as error:
        print(f"grouping qualification failed: {error}", file=sys.stderr)
        sys.exit(1)
