"""The offline chained paired index multiplies only retained paired ratios."""
import copy
import json
import math
from pathlib import Path
import tempfile
import unittest

from gammabench.catalog import _proposed_snapshots, build_catalog
from gammabench.ci_history import chain_projection

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "https://github.com/example/tool"


def sha(index):
    return f"{index:040x}"


def run(index, *, baseline=None, candidate=None, ratio=1.1, run_id=None, attempt=1, hour=None,
        workload="w1", corpus="c1", config="k1", environment=None, fixed_tools=None, contract=None,
        host="CPU A", build="lock-1", policy="p1", adapter="a1", validation="passed",
        baseline_validation="passed", status="comparable", pairs=1, pr=None, benchmark="bench",
        metric="seconds", case="case", reason=""):
    """One retained discovery capture with a paired baseline and candidate."""
    baseline = sha(index) if baseline is None else baseline
    candidate = sha(index + 1) if candidate is None else candidate
    snapshot_id = f"{benchmark}-run-{index}-{attempt}"
    context = {"host": {"cpu_model": host}, "build": {"cargo_lock_sha256": build}, "policy": policy,
               "adapter": adapter, "controller": "ctrl",
               "environment": environment if environment is not None else {"OMP_NUM_THREADS": "1"},
               "fixed_tools": fixed_tools if fixed_tools is not None else {"hyperfine": {"sha256": "h"}}}
    snapshot = {
        "id": snapshot_id, "created_at": hour or f"2026-01-{1 + index // 24:02d}T{index % 24:02d}:00:00+00:00",
        "schedule": {"repeats": 3},
        "contracts": {"contract": contract if contract is not None else {"description": "fixed"}},
        "provenance": {
            "ci": {"run_id": 1000 + index if run_id is None else run_id, "run_attempt": attempt, "pr": pr,
                   "repository_url": REPOSITORY},
            "ci_gate": {"phase": "discovery", "identity": {
                "baseline": {"commit": baseline, "corpus_sha256": corpus, "config_sha256": config},
                "candidate": {"commit": candidate, "corpus_sha256": corpus, "config_sha256": config}}},
        },
    }

    def series(variant, revision, validation_status):
        return {"id": f"{snapshot_id}:{variant}:{metric}", "snapshot_id": snapshot_id, "case": case,
                "task": variant, "engine": "tool", "variant": variant, "metric": metric, "unit": "s",
                "scope": "process", "direction": "lower", "contract": "contract",
                "workload": {"sha256": workload}, "count": 3, "median": 1.0, "minimum": 0.9, "maximum": 1.1,
                "missing_values": 0, "statuses": {"completed": 3},
                "samples": [{"repeat": repeat} for repeat in range(3)],
                "validation_status": validation_status, "validation_reason": "",
                "implementation": {"tool_id": "tool", "way_id": "default"},
                "history": {"kind": "ci-gate", "reason": reason, "revision": revision, "capture": "timing",
                            "repository": REPOSITORY, "context": context}}
    base = series("baseline", baseline, baseline_validation)
    cand = series("candidate", candidate, validation)
    comparisons = [{"baseline": base["id"], "candidate": cand["id"], "status": status,
                    "ratio": {"median": ratio}, "speedup": {"median": None}}] * pairs
    return {"snapshots": [snapshot], "series": [base, cand], "comparisons": comparisons, "availability": []}


def chain(analyses, benchmark="bench", **options):
    return chain_projection([{"id": benchmark, "analyses": analyses}], **options)[benchmark]


def candidate(analysis):
    return next(item["id"] for item in analysis["series"] if item["variant"] == "candidate")


class ChainedPairedIndexTests(unittest.TestCase):
    def test_contiguous_runs_multiply_stored_ratios_from_the_first_baseline(self):
        runs = [run(0, ratio=1.25), run(1, ratio=0.5), run(2, ratio=3.0)]
        result = chain(runs)
        expected = 1.25
        first = result[candidate(runs[0])]
        self.assertEqual(first, {"chainIndex": repr(1.25), "chainAnchor": sha(0), "chainSegment": "bench:case:seconds:seg-1",
                                 "chainLength": 1, "chainBreak": None, "comparisonKind": "revision"})
        for length, (analysis, ratio) in enumerate(zip(runs[1:], (0.5, 3.0)), start=2):
            expected *= ratio
            value = result[candidate(analysis)]
            self.assertEqual(value["chainIndex"], repr(expected))
            self.assertEqual((value["chainAnchor"], value["chainSegment"], value["chainLength"], value["chainBreak"]),
                             (sha(0), "bench:case:seconds:seg-1", length, None))
        # Baselines are never chained.
        baseline = next(item["id"] for item in runs[0]["series"] if item["variant"] == "baseline")
        self.assertEqual(result[baseline]["comparisonKind"], "unavailable")
        self.assertIsNone(result[baseline]["chainIndex"])

    def test_binary64_spelling_round_trips(self):
        ratios = (1.0008523819457753, 1.006315926054117, 0.9899639412094409)
        result = chain([run(index, ratio=ratio) for index, ratio in enumerate(ratios)])
        product = ratios[0] * ratios[1] * ratios[2]
        value = result[candidate(run(2))]["chainIndex"]
        self.assertIsInstance(value, str)
        self.assertEqual(float(value), product)

    def test_within_commit_comparisons_are_never_chained(self):
        runs = [run(index, baseline=sha(50 + index), candidate=sha(50 + index)) for index in range(3)]
        for analysis in runs:
            self.assertEqual(chain(runs)[candidate(analysis)],
                             {"chainIndex": None, "chainAnchor": sha(50 + runs.index(analysis)), "chainSegment": None,
                              "chainLength": None, "chainBreak": None, "comparisonKind": "within-commit"})

    def test_runner_build_policy_adapter_and_controller_changes_do_not_split(self):
        runs = [run(0), run(1, host="CPU B", build="lock-2", policy="p2", adapter="a2")]
        value = chain(runs)[candidate(runs[1])]
        self.assertEqual((value["chainLength"], value["chainBreak"]), (2, None))

    def test_measurement_boundary_changes_start_named_segments(self):
        cases = {
            "Config changed": {"config": "k2"},
            "Workload and corpus changed": {"workload": "w2", "corpus": "c2"},
            "Workload, corpus and config changed": {"workload": "w2", "corpus": "c2", "config": "k2"},
            "Contract or scope changed": {"contract": {"description": "other"}},
            "Measurement environment changed": {"environment": {"OMP_NUM_THREADS": "2"}},
            "Fixed tools changed": {"fixed_tools": {"hyperfine": {"sha256": "other"}}},
        }
        for reason, change in cases.items():
            with self.subTest(reason=reason):
                runs = [run(0, ratio=2.0), run(1, ratio=1.5, **change), run(2, ratio=4.0, **change)]
                result = chain(runs)
                restart = result[candidate(runs[1])]
                self.assertEqual((restart["chainIndex"], restart["chainAnchor"], restart["chainSegment"],
                                  restart["chainLength"], restart["chainBreak"]),
                                 (repr(1.5), sha(1), "bench:case:seconds:seg-2", 1, reason))
                follow = result[candidate(runs[2])]
                self.assertEqual((follow["chainIndex"], follow["chainLength"], follow["chainBreak"]),
                                 (repr(6.0), 2, None))

    def test_commit_chain_gap_restarts(self):
        runs = [run(0), run(5)]
        value = chain(runs)[candidate(runs[1])]
        self.assertEqual((value["chainBreak"], value["chainLength"], value["chainAnchor"]), ("Commit chain gap", 1, sha(5)))

    def test_unqualified_previous_runs_break_and_stay_unavailable(self):
        for change in ({"validation": "failed"}, {"baseline_validation": "failed"}, {"status": "suppressed"},
                       {"pairs": 2}, {"ratio": 0.0}, {"ratio": -1.0}, {"ratio": math.inf}, {"ratio": None},
                       {"reason": "No retained source binding"}):
            with self.subTest(change=change):
                runs = [run(0), run(1, **change), run(2)]
                result = chain(runs)
                self.assertEqual(result[candidate(runs[1])]["comparisonKind"], "unavailable")
                self.assertIsNone(result[candidate(runs[1])]["chainIndex"])
                after = result[candidate(runs[2])]
                self.assertEqual((after["chainBreak"], after["chainLength"], after["chainSegment"]),
                                 ("Previous run unavailable or unqualified", 1, "bench:case:seconds:seg-2"))

    def test_first_eligible_step_has_no_break_even_after_unqualified_runs(self):
        runs = [run(0, validation="failed"), run(1)]
        value = chain(runs)[candidate(runs[1])]
        self.assertEqual((value["chainBreak"], value["chainLength"], value["chainSegment"]),
                         (None, 1, "bench:case:seconds:seg-1"))

    def test_incomplete_candidate_is_unqualified(self):
        runs = [run(0), run(1), run(2)]
        runs[1]["series"][1]["samples"] = [{"repeat": 0}, {"repeat": 0}, {"repeat": 1}]
        self.assertIsNone(chain(runs)[candidate(runs[1])]["chainIndex"])
        self.assertEqual(chain(runs)[candidate(runs[2])]["chainBreak"], "Previous run unavailable or unqualified")

    def test_intervening_repository_run_without_this_workload_breaks(self):
        runs = [run(0), run(2, baseline=sha(1))]
        other = run(1, benchmark="other")
        workspaces = [{"id": "bench", "analyses": runs}, {"id": "other", "analyses": [other]}]
        value = chain_projection(workspaces)["bench"][candidate(runs[1])]
        self.assertEqual(value["chainBreak"], "Intervening CI run missing this workload")
        # Without the other workload's run the same pair is contiguous.
        self.assertIsNone(chain(runs)[candidate(runs[1])]["chainBreak"])

    def test_missing_series_in_an_attempted_run_counts_as_unavailable(self):
        runs = [run(0), run(1, metric="other"), run(2, baseline=sha(1))]
        value = chain(runs)[candidate(runs[2])]
        self.assertEqual(value["chainBreak"], "Previous run unavailable or unqualified")

    def test_repeated_runs_restart(self):
        runs = [run(0), run(1, run_id=1000, attempt=2, baseline=sha(0), candidate=sha(1))]
        value = chain(runs)[candidate(runs[1])]
        self.assertEqual((value["chainBreak"], value["chainLength"]), ("Non-contiguous or repeated run", 1))

    def test_proposed_captures_do_not_join_or_alter_main_segments(self):
        main = [run(0, ratio=2.0), run(2, baseline=sha(1), ratio=3.0)]
        proposal = run(1, ratio=5.0, pr=7)
        main_only = chain(copy.deepcopy(main))
        result = chain(main + [proposal])
        self.assertEqual(result[candidate(main[1])], main_only[candidate(main[1])])
        self.assertEqual(result[candidate(proposal)],
                         {"chainIndex": None, "chainAnchor": sha(1), "chainSegment": None, "chainLength": None,
                          "chainBreak": None, "comparisonKind": "revision"})
        named = run(1, ratio=5.0)
        named_result = chain(main + [named], proposed_snapshots={named["snapshots"][0]["id"]})
        self.assertEqual(named_result[candidate(main[1])], main_only[candidate(main[1])])
        self.assertIsNone(named_result[candidate(named)]["chainIndex"])

    def test_non_ci_series_default_to_unavailable(self):
        analysis = run(0)
        analysis["snapshots"][0]["provenance"] = {}
        for item in analysis["series"]:
            self.assertEqual(chain([analysis])[item["id"]],
                             {"chainIndex": None, "chainAnchor": None, "chainSegment": None, "chainLength": None,
                              "chainBreak": None, "comparisonKind": "unavailable"})

    def test_separate_series_have_independent_segment_identities(self):
        runs = [run(0), run(1)]
        for analysis in runs:
            extra = copy.deepcopy(analysis["series"])
            for item in extra:
                item["id"] += ":other-way"
                item["implementation"]["way_id"] = "other"
            pair = analysis["comparisons"][0]
            analysis["series"] += extra
            analysis["comparisons"].append({**pair, "baseline": extra[0]["id"], "candidate": extra[1]["id"]})
        result = chain(runs)
        candidates = [item["id"] for analysis in runs for item in analysis["series"] if item["variant"] == "candidate"]
        self.assertEqual(len({result[identifier]["chainSegment"] for identifier in candidates}), 2)
        self.assertTrue(all(result[identifier]["chainLength"] in (1, 2) for identifier in candidates))
        self.assertEqual(sorted(result[identifier]["chainLength"] for identifier in candidates), [1, 1, 2, 2])

    def test_projection_does_not_mutate_retained_analyses(self):
        runs = [run(0), run(1, config="k2"), run(2, validation="failed")]
        before = copy.deepcopy(runs)
        chain(runs)
        self.assertEqual(runs, before)

    def test_same_timestamp_intervening_run_and_nonadjacent_candidate_reset_segment(self):
        # Intervening repository run sharing the start timestamp with an intermediate run_id.
        runs = [
            run(0, run_id=100, hour="2026-12-01T12:00:00+00:00", ratio=1.1),
            run(1, run_id=102, hour="2026-12-02T12:00:00+00:00", ratio=1.2),
        ]
        other = run(0, benchmark="other", case="other", run_id=101,
                    hour="2026-12-01T12:00:00+00:00", ratio=1.0)
        res = chain_projection([{"id": "bench", "analyses": runs},
                                {"id": "other", "analyses": [other]}])["bench"]
        self.assertEqual(res[candidate(runs[1])]["chainBreak"], "Intervening CI run missing this workload")
        self.assertEqual(res[candidate(runs[1])]["chainLength"], 1)

        # Nonadjacent repeated candidate commit A -> B -> C -> B breaks the segment.
        cycle = [
            run(0, baseline=sha(0), candidate=sha(1), run_id=200, ratio=1.1),
            run(1, baseline=sha(1), candidate=sha(2), run_id=201, ratio=1.1),
            run(2, baseline=sha(2), candidate=sha(1), run_id=202, ratio=1.1),
        ]
        cres = chain(cycle)
        self.assertEqual(cres[candidate(cycle[2])]["chainBreak"], "Non-contiguous or repeated run")
        self.assertEqual(cres[candidate(cycle[2])]["chainLength"], 1)

    def test_preview_file_names_proposed_snapshots(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.assertEqual(_proposed_snapshots(root), set())
            (root / "web").mkdir()
            (root / "web/preview.json").write_text(json.dumps({"snapshots": ["a", "b"]}))
            self.assertEqual(_proposed_snapshots(root), {"a", "b"})


@unittest.skipUnless((ROOT / "web/benchmarks.json").is_file(), "Repository catalog is required")
class RepositoryCatalogChainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        registry = json.loads((ROOT / "web/benchmarks.json").read_text())
        identifiers = {entry["id"] for entry in registry["benchmarks"]}
        if not {"gammaloop-ci-gl15", "gammaloop-ci-gl04-q1-squared-ltd-vs-cff-4d"} <= identifiers:
            raise unittest.SkipTest("GammaLoop CI history is not registered")
        cls.catalog = build_catalog(ROOT, include_workspaces=True)
        cls.workspaces = {workspace["id"]: workspace for workspace in cls.catalog["workspaces"]}

    def candidates(self, benchmark, metric=None):
        workspace = self.workspaces[benchmark]
        rows = []
        for analysis in workspace["analyses"]:
            snapshots = {snapshot["id"]: snapshot for snapshot in analysis["snapshots"]}
            for item in analysis["series"]:
                if item["variant"] == "candidate" and (metric is None or item["metric"] == metric):
                    rows.append((snapshots[item["snapshot_id"]]["created_at"], item,
                                 workspace["display_values"]["chains"][item["id"]]))
        return [row[1:] for row in sorted(rows, key=lambda row: row[0])]

    def test_every_series_has_a_chain_entry_and_display_values_are_unchanged(self):
        for workspace in self.catalog["workspaces"]:
            values = workspace["display_values"]
            self.assertEqual(set(values), {"series", "comparisons", "chains"})
            series = {item["id"] for analysis in workspace["analyses"] for item in analysis["series"]}
            self.assertEqual(set(values["chains"]), series)
            self.assertEqual(set(values["series"]), series)

    def test_gl15_has_three_clean_segments(self):
        rows = self.candidates("gammaloop-ci-gl15", "generation_seconds")
        self.assertGreaterEqual(len(rows), 30)
        all_chains = [value for _, value in rows]
        self.assertTrue(all(value["comparisonKind"] == "revision" for value in all_chains))

        # Historical baseline prefix (first 30 recorded runs) keeps its exact
        # three segments and chained ratio product even as new CI runs land.
        prefix = rows[:30]
        chains = [value for _, value in prefix]
        self.assertEqual(len({value["chainSegment"] for value in chains}), 3)
        breaks = {index: value["chainBreak"] for index, value in enumerate(chains) if value["chainBreak"]}
        self.assertEqual(breaks, {2: "Config changed", 6: "Workload and corpus changed"})
        self.assertTrue(prefix[2][0]["history"]["revision"].startswith("f2a0f6f"))
        self.assertTrue(prefix[6][0]["history"]["revision"].startswith("cd79757"))
        self.assertEqual([value["chainLength"] for value in chains[6:]], list(range(1, 25)))
        self.assertEqual(len({value["chainAnchor"] for value in chains[6:]}), 1)
        prefix_final = float(chains[-1]["chainIndex"])
        self.assertAlmostEqual(prefix_final, 1.45, delta=0.01)
        product = 1.0
        for item, _ in prefix[6:]:
            analysis = next(analysis for analysis in self.workspaces["gammaloop-ci-gl15"]["analyses"]
                            if any(entry["id"] == item["id"] for entry in analysis["series"]))
            product *= next(pair["ratio"]["median"] for pair in analysis["comparisons"] if pair["candidate"] == item["id"])
        self.assertEqual(prefix_final, product)

        # Verify the latest segment stays internally consistent through HEAD.
        latest_seg = all_chains[-1]["chainSegment"]
        latest_rows = [(item, value) for item, value in rows if value["chainSegment"] == latest_seg]
        self.assertEqual(
            [value["chainLength"] for _, value in latest_rows],
            list(range(1, len(latest_rows) + 1)),
        )
        latest_product = 1.0
        for item, _ in latest_rows:
            analysis = next(analysis for analysis in self.workspaces["gammaloop-ci-gl15"]["analyses"]
                            if any(entry["id"] == item["id"] for entry in analysis["series"]))
            latest_product *= next(pair["ratio"]["median"] for pair in analysis["comparisons"] if pair["candidate"] == item["id"])
        self.assertEqual(float(latest_rows[-1][1]["chainIndex"]), latest_product)

    def test_gl04_ltd_vs_cff_is_within_commit_and_never_chained(self):
        rows = self.candidates("gammaloop-ci-gl04-q1-squared-ltd-vs-cff-4d")
        self.assertGreaterEqual(len({item["snapshot_id"] for item, _ in rows}), 28)
        for item, value in rows:
            self.assertEqual(value["comparisonKind"], "within-commit")
            self.assertIsNone(value["chainIndex"])
            self.assertIsNone(value["chainSegment"])
            self.assertEqual(value["chainAnchor"], item["history"]["revision"])


if __name__ == "__main__":
    unittest.main()
