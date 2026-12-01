import importlib.util
import json
import os
import shutil
import subprocess
import unittest
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import test_gate

from gammabench.ci import (
    assemble_previews,
    ingest,
    inventory,
    prepare_preview,
    prune_previews,
    validate_bundle,
)
from gammabench.snapshot import write_json

ROOT = Path(__file__).resolve().parents[1]


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_gate.GateTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.checkout = self.root / "checkout"
        self.checkout.mkdir()
        (self.checkout / "flake.nix").write_text("{}")
        (self.checkout / "snapshots").mkdir()
        (self.checkout / "docs/results").mkdir(parents=True)
        write_json(
            self.checkout / "web/benchmarks.json",
            {
                "schema_version": 1,
                "families": [],
                "benchmarks": [],
                "subjects": {},
                "default_benchmark": None,
            },
        )

    def bundle(
        self,
        *,
        event="pull_request",
        run_id=10,
        mode="clean",
        baseline="a" * 40,
        candidate="b" * 40,
        measured_baseline=None,
        measured_candidate=None,
    ):
        ci = {
            "repository": "alphal00p/gammaloop",
            "repository_url": "https://github.com/alphal00p/gammaloop",
            "candidate": candidate,
            "framework_revision": "f" * 40,
            "baseline": baseline,
            "run_id": run_id,
            "run_attempt": 1,
            "event": event,
            "pr": 123 if event == "pull_request" else None,
        }
        self.fixture.suite["ci"] = ci
        self.fixture.suite["gate"]["baseline"]["commit"] = measured_baseline or baseline
        self.fixture.suite["gate"]["candidate"]["commit"] = (
            measured_candidate or candidate
        )
        status, public = self.fixture.capture(mode, label=f"ci-{event}-{run_id}")
        bundle = self.root / "bundle"
        bundle.mkdir()
        shutil.move(public, bundle / "demo")
        write_json(
            bundle / "run.json",
            {"schema_version": 1, "ci": ci, "cases": ["demo"], "status": status},
        )
        return bundle

    def test_legacy_reports_revalidate_without_rewriting_evidence(self):
        from gammabench.gate_policy import PairedGate

        analyze = PairedGate.analyze

        def legacy(checker, data):
            report = analyze(checker, data)
            del report["strict_correctness_mismatches"]
            del report["certified_zero_components"]
            return report

        with patch.object(PairedGate, "analyze", legacy):
            bundle = self.bundle(mode="wrong")
        before = inventory(bundle)
        run, _, _ = validate_bundle(bundle)
        self.assertEqual(run["status"], 1)
        self.assertEqual(inventory(bundle), before)
        gate_path = bundle / "demo/gate.json"
        gate = json.loads(gate_path.read_text())
        gate["report"]["metrics"]["seconds"]["discovery"]["candidate_median"] += 1
        write_json(gate_path, gate)
        with self.assertRaisesRegex(ValueError, "Final gate outcome"):
            validate_bundle(bundle)

    def test_missing_or_incorrect_new_diagnostics_are_rejected(self):
        bundle = self.bundle()
        gate_path = bundle / "demo/gate.json"
        original = json.loads(gate_path.read_text())
        for key in ("strict_correctness_mismatches", "certified_zero_components"):
            for remove in (False, True):
                gate = json.loads(json.dumps(original))
                if remove:
                    del gate["report"][key]
                else:
                    gate["report"][key] += 1
                write_json(gate_path, gate)
                with self.assertRaisesRegex(ValueError, "Final gate outcome"):
                    validate_bundle(bundle)

    def test_decimal_reports_cannot_use_the_legacy_diagnostic_exception(self):
        from gammabench.ci import _report_matches

        modern = {
            "status": 0,
            "correctness_mismatches": 0,
            "strict_correctness_mismatches": 0,
            "certified_zero_components": 0,
        }
        legacy = {"status": 0, "correctness_mismatches": 0}
        self.assertFalse(
            _report_matches(legacy, modern, {"correctness_format": "decimal"})
        )
        self.assertFalse(_report_matches(legacy, modern, {"certified_zero": {}}))

    def test_within_candidate_comparison_keeps_actual_measured_identity(self):
        bundle = self.bundle(measured_baseline="b" * 40)
        run, _, _ = validate_bundle(bundle)
        self.assertEqual(run["ci"]["baseline"], "a" * 40)
        result = ingest(bundle, self.checkout, channel="pr", current_head="b" * 40)
        summary = json.loads((self.checkout / result["path"] / "run.json").read_text())
        self.assertEqual(summary["rows"][0]["baseline"], "b" * 40)
        self.assertEqual(summary["rows"][0]["comparison"], "within-candidate")
        site = self.root / "site"
        site.mkdir()
        assemble_previews(self.checkout, site, ROOT, main_root=self.checkout)
        page = site / result["path"] / "summary.html"
        self.assertIn("Comparison within candidate", page.read_text())
        from test_inline_list import ListElements

        history = ListElements((site / result["path"] / "explore.html").read_text()).model
        self.assertTrue(all(r["baselineCommit"] == "b" * 40 for r in history["records"]))

    def test_unrelated_measured_baseline_is_rejected(self):
        bundle = self.bundle(measured_baseline="c" * 40)
        with self.assertRaisesRegex(ValueError, "Measured commit"):
            validate_bundle(bundle)

    def test_measured_candidate_must_match_the_original_run(self):
        bundle = self.bundle(measured_candidate="c" * 40)
        with self.assertRaisesRegex(ValueError, "Measured commit"):
            validate_bundle(bundle)

    def test_pr_capture_is_isolated_idempotent_and_renders_nested_site(self):
        bundle = self.bundle()
        result = ingest(bundle, self.checkout, channel="pr", current_head="b" * 40)
        self.assertEqual(result["status"], "registered")
        self.assertEqual(
            ingest(bundle, self.checkout, channel="pr", current_head="b" * 40)[
                "status"
            ],
            "unchanged",
        )
        self.assertEqual(
            json.loads((self.checkout / "web/benchmarks.json").read_text())[
                "benchmarks"
            ],
            [],
        )
        site = self.root / "site"
        site.mkdir()
        assemble_previews(self.checkout, site, ROOT, main_root=self.checkout)
        page = site / result["path"] / "index.html"
        self.assertTrue(page.exists())
        self.assertIn("PR #123", page.read_text())
        self.assertTrue((site / "previews/pr-123/index.html").exists())
        self.assertTrue((site / "previews/index.html").exists())
        self.assertTrue((page.parent / "explore.html").exists())
        self.assertIn('http-equiv="refresh"', page.read_text())
        self.assertIn("explore.html?tab=history", page.read_text())
        self.assertTrue((page.parent / "summary.html").exists())
        history = (page.parent / "explore.html").read_text()
        from test_inline_list import ListElements

        model = ListElements(history).model
        self.assertTrue(any(r["proposed"] and r["history"] for r in model["records"]))
        self.assertIn("Proposed PR #123", history)
        self.assertTrue(
            list((page.parent / "snapshots/measured").glob("*/files.sha256.json"))
        )

    def test_main_registration_preserves_gate_failure(self):
        bundle = self.bundle(event="push", mode="wrong")
        result = ingest(bundle, self.checkout, channel="main")
        catalog = json.loads((self.checkout / "web/benchmarks.json").read_text())
        self.assertEqual(catalog["benchmarks"][0]["id"], "gammaloop-ci-demo")
        self.assertIn(
            "Regression or correctness failure",
            (self.checkout / result["path"] / "index.html").read_text(),
        )

    def test_stale_completion_cannot_become_current_head(self):
        bundle = self.bundle()
        ingest(bundle, self.checkout, channel="pr", current_head="c" * 40)
        entry = json.loads((self.checkout / "previews/index.json").read_text())[
            "pull_requests"
        ]["123"]
        self.assertIsNone(entry["latest"])
        self.assertEqual(len(entry["captures"]), 1)
        site = self.root / "stale-site"
        assemble_previews(self.checkout, site, ROOT, main_root=self.checkout)
        self.assertNotIn(
            'http-equiv="refresh"', (site / "previews/pr-123/index.html").read_text()
        )

    def test_preview_without_measurements_still_shows_main_and_failure(self):
        main = self.root / "main"
        shutil.copytree(self.checkout, main)
        bundle = self.bundle(event="push")
        ingest(bundle, main, channel="main")
        manifest = json.loads((bundle / "run.json").read_text())
        manifest.update(cases=[], status=2)
        manifest["ci"].update(event="pull_request", pr=123, run_id=20)
        failed = self.root / "failed"
        failed.mkdir()
        write_json(failed / "run.json", manifest)
        result = ingest(failed, self.checkout, channel="pr", current_head="b" * 40)
        site = self.root / "failed-site"
        assemble_previews(self.checkout, site, ROOT, main_root=main)
        page = (site / result["path"] / "explore.html").read_text()
        self.assertIn("Inconclusive", page)
        self.assertIn("No candidate measurements are available", page)
        from test_inline_list import ListElements

        records = ListElements(page).model["records"]
        self.assertTrue(records)
        self.assertTrue(all(not r["proposed"] for r in records))

    def test_multiple_prs_and_older_runs_preserve_latest_and_build_failure_page(self):
        bundle = self.bundle()
        manifest = json.loads((bundle / "run.json").read_text())
        empty = self.root / "build-failure"
        empty.mkdir()
        manifest.update(cases=[], status=2)
        ci = manifest["ci"]
        for pr, run in ((123, 20), (124, 30), (123, 10)):
            ci.update(pr=pr, run_id=run)
            write_json(empty / "run.json", manifest)
            ingest(empty, self.checkout, channel="pr", current_head="b" * 40)
        index = json.loads((self.checkout / "previews/index.json").read_text())[
            "pull_requests"
        ]
        self.assertEqual(len(index), 2)
        self.assertTrue(index["123"]["latest"].endswith("/20-1"))
        site = self.root / "failure-site"
        # Match the workflow's relative destination, which must be resolved
        # before the builder changes cwd to its temporary content checkout.
        assemble_previews(
            self.checkout, os.path.relpath(site), ROOT, main_root=self.checkout
        )
        self.assertTrue((site / "previews/pr-123/index.html").is_file())
        self.assertTrue((site / "previews/pr-124/index.html").is_file())
        self.assertIn(
            "Inconclusive", (site / index["123"]["latest"] / "index.html").read_text()
        )

    def test_unknown_files_or_wrong_source_run_are_rejected(self):
        bundle = self.bundle()
        with self.assertRaises(ValueError):
            validate_bundle(bundle, {"run_id": 999})
        (bundle / "private.log").write_text("must not be published")
        with self.assertRaises(ValueError):
            validate_bundle(bundle)

    def test_main_history_rejects_pr_delivery(self):
        with self.assertRaises(ValueError):
            ingest(self.bundle(), self.checkout, channel="main")

    def test_preview_combines_main_history_without_changing_either_archive(self):
        main = self.root / "main"
        shutil.copytree(self.checkout, main)
        ingest(self.bundle(event="push"), main, channel="main")
        fixture = test_gate.GateTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(self, "fixture", fixture),
            patch.object(self, "root", fixture.root),
        ):
            bundle = self.bundle(run_id=20, baseline="b" * 40, candidate="c" * 40)
        result = ingest(bundle, self.checkout, channel="pr", current_head="c" * 40)
        source = self.checkout / result["path"]
        before_main, before_pr = inventory(main), inventory(source)
        prepared = self.root / "prepared"
        prepared.mkdir()
        registry, proposals = prepare_preview(source, prepared, main)
        entry = registry["benchmarks"][0]
        self.assertEqual(len(entry["analyses"]), 2)
        self.assertEqual(proposals, ["ci-pull_request-20-discovery"])
        self.assertTrue(
            (
                prepared / "snapshots/measured/ci-push-10-discovery/files.sha256.json"
            ).exists()
        )
        site = self.root / "combined-site"
        assemble_previews(self.checkout, site, ROOT, main_root=main)
        from test_inline_list import ListElements

        page = site / result["path"] / "explore.html"
        history = [r for r in ListElements(page.read_text()).model["records"] if r["history"]]
        self.assertEqual(
            {point["commit"] for point in history}, {"b" * 40, "c" * 40}
        )
        proposed = [
            point
            for point in history
            if point["proposed"]
        ]
        self.assertEqual(len(proposed), 1)
        self.assertEqual(proposed[0]["commit"], "c" * 40)
        self.assertEqual(proposed[0]["baselineCommit"], "b" * 40)
        self.assertEqual(proposed[0]["pr"], 123)
        self.assertIn('data-list-view="history" aria-pressed="true"', page.read_text())
        self.assertEqual(inventory(main), before_main)
        self.assertEqual(inventory(source), before_pr)
        stable = (site / "previews/pr-123/index.html").read_text()
        self.assertIn('http-equiv="refresh"', stable)
        self.assertIn("20-1/index.html", stable)
        self.assertTrue((site / "previews/pr-123/runs.html").is_file())

    def test_conflicting_duplicate_is_rejected(self):
        bundle = self.bundle()
        ingest(bundle, self.checkout, channel="pr", current_head="b" * 40)
        run = json.loads((bundle / "run.json").read_text())
        run["created_at"] = "2026-10-15T00:00:00+00:00"
        write_json(bundle / "run.json", run)
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            ingest(bundle, self.checkout, channel="pr", current_head="b" * 40)

    def test_publisher_retries_git_race_and_preserves_concurrent_commit(self):
        spec = importlib.util.spec_from_file_location(
            "publish_ci", ROOT / "scripts/publish-ci.py"
        )
        publisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(publisher)
        bundle = self.bundle()
        archive = self.root / "artifact.zip"
        with zipfile.ZipFile(archive, "w") as output:
            for path in bundle.rglob("*"):
                if path.is_file():
                    output.write(path, path.relative_to(bundle))
        remote, racer = self.root / "remote.git", self.root / "racer"
        real_run = subprocess.run

        def git(cwd, *args):
            return real_run(
                ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
            )

        git(self.root, "init", "--bare", str(remote))
        racer.mkdir()
        git(racer, "init")
        git(racer, "config", "user.name", "Test publisher")
        git(racer, "config", "user.email", "test@example.invalid")
        git(racer, "checkout", "-b", "pr-results")
        (racer / "concurrent-capture.txt").write_text("retained")
        git(racer, "add", ".")
        git(racer, "commit", "-m", "concurrent publication")
        raced = []

        def command(argv, **kwargs):
            argv = list(argv)
            if (
                argv[:1] == ["git"]
                and "https://github.com/alphal00p/gammabench.git" in argv
            ):
                argv[-1] = str(remote)
            if argv[:1] == ["git"] and "push" in argv and not raced:
                git(racer, "push", str(remote), "HEAD:refs/heads/pr-results")
                raced.append(True)
            return real_run(argv, **kwargs)

        dispatches = []

        def github(endpoint, *, publisher=False, payload=None, output=None):
            if endpoint.endswith("/attempts/1"):
                return {
                    "path": ".github/workflows/nixci-readiness.yml",
                    "status": "completed",
                    "event": "pull_request",
                    "head_repository": {"full_name": "alphal00p/gammaloop"},
                    "head_sha": "b" * 40,
                    "pull_requests": [{"number": 123}],
                }
            if endpoint.endswith("/pulls/123"):
                return {
                    "head": {
                        "repo": {"full_name": "alphal00p/gammaloop"},
                        "sha": "b" * 40,
                    }
                }
            if "/pulls?state=open" in endpoint:
                return [{"number": 123}]
            if "/artifacts?" in endpoint:
                return {
                    "artifacts": [
                        {"id": 1, "name": "gammabench-10-1", "expired": False}
                    ]
                }
            if endpoint.endswith("/zip"):
                output.write(archive.read_bytes())
                return None
            if endpoint.endswith("/dispatches"):
                dispatches.append(payload)
                return None
            raise AssertionError(endpoint)

        with (
            patch.object(publisher, "github", side_effect=github),
            patch.object(publisher.subprocess, "run", side_effect=command),
            patch.object(publisher.time, "sleep"),
            patch.dict(
                os.environ, {"GAMMABENCH_PUBLISH_TOKEN": "test-only-placeholder"}
            ),
        ):
            publisher.publish(SimpleNamespace(run_id=10, attempt=1))
        self.assertTrue(raced)
        self.assertEqual(len(dispatches), 1)
        listing = git(
            self.root,
            "--git-dir=" + str(remote),
            "ls-tree",
            "-r",
            "--name-only",
            "pr-results",
        ).stdout
        self.assertIn("concurrent-capture.txt", listing)
        self.assertIn("previews/index.json", listing)

    def test_archive_rejects_traversal(self):
        spec = importlib.util.spec_from_file_location(
            "publish_ci", ROOT / "scripts/publish-ci.py"
        )
        publisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(publisher)
        archive = self.root / "unsafe.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("../escaped", "unsafe")
        with self.assertRaises(ValueError):
            publisher.extract(archive, self.root / "extracted")

    def test_preview_reuses_main_evidence_and_assets_without_duplication(self):
        main = self.root / "main"
        shutil.copytree(self.checkout, main)
        for name in ("src", "scripts", "web"):
            shutil.copytree(ROOT / name, main / name, dirs_exist_ok=True)
        shutil.copyfile(ROOT / "artifacts.json", main / "artifacts.json")
        write_json(
            main / "web/benchmarks.json",
            {
                "schema_version": 1,
                "families": [],
                "benchmarks": [],
                "subjects": {},
                "default_benchmark": None,
            },
        )
        ingest(self.bundle(event="push"), main, channel="main")
        fixture = test_gate.GateTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(self, "fixture", fixture),
            patch.object(self, "root", fixture.root),
        ):
            bundle = self.bundle(run_id=20, baseline="b" * 40, candidate="c" * 40)
        result = ingest(bundle, self.checkout, channel="pr", current_head="c" * 40)
        site = self.root / "full-site"
        subprocess.run(
            ["bash", str(ROOT / "scripts/build-pages.sh"), str(site)],
            cwd=main,
            env=os.environ | {"GAMMABENCH_CONTENT_ROOT": str(main)},
            check=True,
        )
        assemble_previews(self.checkout, site, ROOT, main_root=main)
        preview_dir = site / result["path"]
        main_report = f"gammaloop-{'b' * 40}-10-1-demo"
        pr_report = f"gammaloop-{'c' * 40}-20-1-demo"
        # Main's retained snapshot, report, and shared assets are NOT duplicated.
        self.assertFalse((preview_dir / "assets").exists())
        self.assertFalse(
            (preview_dir / "snapshots/measured/ci-push-10-discovery").exists()
        )
        self.assertFalse((preview_dir / "docs/results" / main_report).exists())
        # PR's own snapshot and report ARE published locally under the preview.
        self.assertTrue(
            (
                preview_dir
                / "snapshots/measured/ci-pull_request-20-discovery/files.sha256.json"
            ).is_file()
        )
        self.assertTrue(
            (preview_dir / "docs/results" / pr_report / "index.html").is_file()
        )
        explore_html = (preview_dir / "explore.html").read_text()
        self.assertIn('data-main-root="../../../../"', explore_html)
        self.assertIn("../../../../assets/list.js", explore_html)
        local_prefixes_attr = explore_html.split('data-local-prefixes="')[1].split('"')[0]
        self.assertIn(f"docs/results/{pr_report}/", local_prefixes_attr)
        self.assertIn("snapshots/measured/ci-pull_request-20-discovery/", local_prefixes_attr)
        self.assertNotIn(main_report, local_prefixes_attr)
        self.assertNotIn("ci-push-10-discovery", local_prefixes_attr)
        nested_html = (preview_dir / "docs/results/index.html").read_text()
        self.assertIn('data-main-root="../../../../../../"', nested_html)
        self.assertIn("../../../../../../assets/list.js", nested_html)

        class LinkCollector(HTMLParser):
            def __init__(self):
                super().__init__()
                self.refs = []

            def handle_starttag(self, tag, attrs):
                for key, value in attrs:
                    if key in ("href", "src") and value:
                        self.refs.append(value)

        for path in site.rglob("*"):
            self.assertFalse(path.is_symlink(), f"Unexpected symlink {path}")
        for page in site.rglob("*.html"):
            if page.name == "404.html":
                continue
            collector = LinkCollector()
            collector.feed(page.read_text())
            for ref in collector.refs:
                parsed = urlsplit(ref)
                if parsed.scheme or parsed.netloc or not parsed.path or parsed.path.startswith("/"):
                    continue
                target = (page.parent / parsed.path).resolve()
                self.assertTrue(
                    target.is_relative_to(site.resolve()),
                    f"{page} link {ref!r} escapes site",
                )
                self.assertTrue(
                    target.exists(),
                    f"Broken link {ref!r} in {page.relative_to(site)} -> {target}",
                )

    def test_prune_previews_removes_closed_prs_and_caps_captures_preserving_latest(self):
        bundle = self.bundle()
        manifest = json.loads((bundle / "run.json").read_text())
        empty = self.root / "prune-empty"
        empty.mkdir()
        manifest.update(cases=[], status=2)
        ci = manifest["ci"]
        # PR 123 has 4 captures with latest = 20-1 (current_head = "d"*40), then an older stale run 5-1.
        for pr, sha, run_id, head in (
            (123, "a" * 40, 10, "a" * 40),
            (123, "b" * 40, 20, "b" * 40),
            (123, "c" * 40, 30, "b" * 40),
            (123, "d" * 40, 40, "b" * 40),
            (124, "e" * 40, 50, "e" * 40),
        ):
            ci.update(pr=pr, candidate=sha, run_id=run_id)
            write_json(empty / "run.json", manifest)
            ingest(empty, self.checkout, channel="pr", current_head=head)
        res = prune_previews(self.checkout, [123], max_captures_per_pr=2)
        self.assertEqual(res["removed_prs"], ["124"])
        self.assertEqual(len(res["removed_captures"]), 2)
        self.assertFalse((self.checkout / "previews/pr-124").exists())
        index = json.loads((self.checkout / "previews/index.json").read_text())[
            "pull_requests"
        ]
        self.assertEqual(list(index.keys()), ["123"])
        self.assertEqual(len(index["123"]["captures"]), 2)
        self.assertEqual(
            index["123"]["latest"],
            f"previews/pr-123/{'b' * 40}/20-1",
        )
        self.assertIn(
            index["123"]["latest"],
            {cap["path"] for cap in index["123"]["captures"]},
        )
        self.assertTrue((self.checkout / index["123"]["latest"]).is_dir())
        self.assertFalse((self.checkout / "previews/pr-123" / ("a" * 40)).exists())
        self.assertFalse((self.checkout / "previews/pr-123" / ("c" * 40)).exists())
        with self.assertRaises(ValueError):
            prune_previews(self.checkout, ["bad"])
        with self.assertRaises(ValueError):
            prune_previews(self.checkout, [123], max_captures_per_pr=0)

    def test_publisher_prunes_closed_prs_on_pr_publish(self):
        spec = importlib.util.spec_from_file_location(
            "publish_ci", ROOT / "scripts/publish-ci.py"
        )
        publisher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(publisher)
        bundle = self.bundle()
        archive = self.root / "archive-prune.zip"
        with zipfile.ZipFile(archive, "w") as output:
            for path in bundle.rglob("*"):
                if path.is_file():
                    output.write(path, path.relative_to(bundle))
        remote, seed = self.root / "prune-remote.git", self.root / "prune-seed"
        real_run = subprocess.run

        def git(cwd, *args):
            return real_run(
                ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
            )

        git(self.root, "init", "--bare", str(remote))
        seed.mkdir()
        git(seed, "init")
        git(seed, "config", "user.name", "Test publisher")
        git(seed, "config", "user.email", "test@example.invalid")
        git(seed, "checkout", "-b", "pr-results")
        stale = self.root / "stale-bundle"
        stale.mkdir()
        manifest = json.loads((bundle / "run.json").read_text())
        manifest.update(cases=[], status=2)
        manifest["ci"].update(pr=999, run_id=1, candidate="a" * 40)
        write_json(stale / "run.json", manifest)
        ingest(stale, seed, channel="pr", current_head="a" * 40)
        git(seed, "add", ".")
        git(seed, "commit", "-m", "seed closed PR 999")
        git(seed, "push", str(remote), "HEAD:refs/heads/pr-results")

        def command(argv, **kwargs):
            argv = list(argv)
            if (
                argv[:1] == ["git"]
                and "https://github.com/alphal00p/gammabench.git" in argv
            ):
                argv[-1] = str(remote)
            return real_run(argv, **kwargs)

        def github(endpoint, *, publisher=False, payload=None, output=None):
            if endpoint.endswith("/attempts/1"):
                return {
                    "path": ".github/workflows/nixci-readiness.yml",
                    "status": "completed",
                    "event": "pull_request",
                    "head_repository": {"full_name": "alphal00p/gammaloop"},
                    "head_sha": "b" * 40,
                    "pull_requests": [{"number": 123}],
                }
            if endpoint.endswith("/pulls/123"):
                return {
                    "head": {
                        "repo": {"full_name": "alphal00p/gammaloop"},
                        "sha": "b" * 40,
                    }
                }
            if "/pulls?state=open" in endpoint:
                return [{"number": 123}]
            if "/artifacts?" in endpoint:
                return {
                    "artifacts": [
                        {"id": 1, "name": "gammabench-10-1", "expired": False}
                    ]
                }
            if endpoint.endswith("/zip"):
                output.write(archive.read_bytes())
                return None
            if endpoint.endswith("/dispatches"):
                return None
            raise AssertionError(endpoint)

        with (
            patch.object(publisher, "github", side_effect=github),
            patch.object(publisher.subprocess, "run", side_effect=command),
            patch.object(publisher.time, "sleep"),
            patch.dict(
                os.environ, {"GAMMABENCH_PUBLISH_TOKEN": "test-only-placeholder"}
            ),
        ):
            publisher.publish(SimpleNamespace(run_id=10, attempt=1))

        listing = git(
            self.root,
            "--git-dir=" + str(remote),
            "ls-tree",
            "-r",
            "--name-only",
            "pr-results",
        ).stdout
        self.assertNotIn("previews/pr-999/", listing)
        self.assertIn("previews/pr-123/", listing)
