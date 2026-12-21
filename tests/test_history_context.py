"""Nix histories vary one declared source while retaining build/runtime controls."""
import copy
import unittest

from gammabench import history_context
from gammabench.report import analyze
from gammabench.snapshot import load
import test_report as report_fixtures

RUNNER_PYTHON = "/nix/store/runner-python/bin/python3"
RUNNER_PYTHON_SHA256 = "5" * 64


def receipt(revision):
    source = {"kind": "git", "url": "https://github.com/alphal00p/gammaloop.git",
              "canonical_project_url": "https://github.com/alphal00p/gammaloop.git",
              "url_kind": "canonical-project", "revision": revision,
              "nar_hash": "subject-nar-" + revision, "store_path": "/nix/store/" + revision + "-source"}
    dependency = {"kind": "git", "url": "https://github.com/symbolica-dev/symbolica.git",
                  "revision": "d" * 40, "nar_hash": "fixed-dependency-nar"}
    executable = {"path": "/nix/store/" + revision + "-driver/bin/driver", "sha256": revision + "a" * 24}
    profile = {"opt_level": 3, "lto": "thin"}
    return {"schema_version": 1, "sources": {"engine": source, "symbolica": dependency},
            "subjects": {"linnet": "engine"},
            "build": {"system": "x86_64-linux", "nixpkgs": {"revision": "e" * 40},
                      "toolchain": {"path": "/nix/store/fixed-rust"}, "framework_sha256": "f" * 64,
                      "hyperfine": {"version": "2.0.0", "revision": "c" * 40},
                      "profile": profile, "adapter": {"path": "/nix/store/" + revision + "-driver"},
                      "executables": {"driver": executable}},
            "comparison_context": {"adapter_sha256": "1" * 64, "profile": profile,
                                   "dependencies": {"engine": copy.deepcopy(source), "symbolica": dependency}}}


def nix_capture(fixture, revision="a" * 40, *, change=None, paired=False):
    def prepare(snapshot, suite):
        versions = [("parent", "a" * 40), ("candidate", "b" * 40)] if paired else [("", revision)]
        receipts = {label: receipt(pin) for label, pin in versions}
        suite["tools"] = {}
        snapshot["tools"] = {}
        # The runner records its own interpreter, which `{python}` expands to.
        snapshot["host"].update(python_executable=RUNNER_PYTHON, python_sha256=RUNNER_PYTHON_SHA256)
        task_map = {}
        for index, task in enumerate(suite["tasks"]):
            label = versions[index][0] if paired else ""
            original = task["id"]
            task["id"] = label + ".generate" if paired else original
            task_map[original] = task
            name = label + ".driver" if paired else "driver"
            executable = receipts[label]["build"]["executables"]["driver"]
            suite["tools"][name] = {"kind": "executable", "version": "driver 1", **executable}
            snapshot["tools"][name] = {"kind": "executable", "tool_path": executable["path"], **executable}
            task.update(tool_ids=[name], argv=["{tool:" + name + "}", "native"],
                        environment={"RAYON_NUM_THREADS": "1", "BENCH_CASE_FILE": "{input:case}"})
            if paired:
                task["variant"] = label
        for record in snapshot["records"]:
            task = task_map[record["task"]]
            name = task["tool_ids"][0]
            executable = snapshot["tools"][name]
            record.update(task=task["id"], variant=task["variant"], cpu=2, measurement_backend="python",
                command=[executable["path"], "native"], command_files_sha256={executable["path"]: executable["sha256"]},
                environment={"RAYON_NUM_THREADS": "1", "BENCH_CASE_FILE": "/tmp/" + snapshot["id"] +
                             "/tasks/" + task["id"] + "/inputs/case"}, stdin="null", timeout_seconds=60)
        if paired:
            snapshot["validation"]["tasks"] = {task["id"]: {"status": "passed", "equivalence_fields": ["output"]}
                for task in suite["tasks"]}
            snapshot["validation"]["equivalence"][0]["tasks"] = [task["id"] for task in suite["tasks"]]
            build_receipt = {"schema_version": 1, "sources": {}, "subjects": {},
                "comparison_context": {"assembly": "packaged-variants-v1"},
                "build": {"variants": {label: {"package_path": "/nix/store/" + label + "-package",
                    "receipt": value, "original_task_variants": {"generate": "native"}}
                    for label, value in receipts.items()}}}
        else:
            build_receipt = receipts[""]
        snapshot["provenance"].update(nix_build=build_receipt, nix_build_receipt="build/nix-build-receipt.json",
            nix_build_receipt_sha256="2" * 64, controller_source_sha256="3" * 64,
            clock="time.perf_counter_ns", measurement_backend={"name": "python", "clock": "time.perf_counter_ns"})
        if change:
            change(snapshot, suite)
    return fixture.snapshot(change=prepare)



class NixHistoryTests(unittest.TestCase):
    def setUp(self):
        self.fixture = report_fixtures.ReportTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def capture(self, *args, **kwargs):
        return nix_capture(self.fixture, *args, **kwargs)

    def first(self, path):
        return next(item for item in analyze(path)["series"] if item["metric"] == "completion_ns")

    def test_actual_source_is_used_instead_of_executable_or_adapter_identity(self):
        path = self.capture()
        original = load(path)
        analysis = analyze(path)
        history = analysis["series"][0]["history"]
        self.assertEqual(history["revision"], "a" * 40)
        self.assertEqual(history["repository"], "https://github.com/alphal00p/gammaloop")
        self.assertEqual(history["reason"], "")
        self.assertEqual(history["evidence"]["source"], original["provenance"]["nix_build"]["sources"]["engine"])
        self.assertEqual(history["evidence"]["executables"], original["provenance"]["nix_build"]["build"]["executables"])
        self.assertEqual(history["evidence"]["runtime_records"][0]["environment"]["RAYON_NUM_THREADS"], "1")
        self.assertEqual(load(path), original)
        # Existing statistics are still derived from their original raw samples.
        self.assertEqual({key: analysis["series"][0][key] for key in ("count", "median", "minimum", "maximum")},
                         {"count": 3, "median": 20, "minimum": 10, "maximum": 30})

    def test_symlinked_declared_executables_keep_their_resolved_runtime_binding(self):
        def symlink(snapshot, suite):
            original = snapshot["tools"]["driver"]["tool_path"]
            resolved = "/nix/store/resolved-driver/bin/driver"
            snapshot["tools"]["driver"]["tool_path"] = resolved
            for record in snapshot["records"]:
                record["command"][0] = resolved
                record["command_files_sha256"] = {resolved: record["command_files_sha256"][original]}
        history = self.first(self.capture(change=symlink))["history"]
        self.assertEqual(history["reason"], "")
        self.assertEqual(history["context"]["runtime"][0]["command"][0], "{tool:driver}")
        self.assertNotEqual(history["evidence"]["executables"]["driver"]["path"],
                            history["evidence"]["runtime_records"][0]["command"][0])

    def test_receipt_project_identity_controls_commit_links(self):
        def fork(snapshot, suite):
            source = snapshot["provenance"]["nix_build"]["sources"]["engine"]
            source["canonical_project_url"] = "https://github.com/example/fork.git"
            source["url"] = source["canonical_project_url"]
            snapshot["provenance"]["nix_build"]["comparison_context"]["dependencies"]["engine"] = copy.deepcopy(source)
        history = self.first(self.capture(change=fork))["history"]
        self.assertEqual(history["repository"], "https://github.com/example/fork")
        self.assertEqual(history["reason"], "")
        def locator(snapshot, suite):
            source = snapshot["provenance"]["nix_build"]["sources"]["engine"]
            source.pop("canonical_project_url")
            source["url"] = "github:example/fork"
            snapshot["provenance"]["nix_build"]["comparison_context"]["dependencies"]["engine"] = copy.deepcopy(source)
        history = self.first(self.capture(change=locator))["history"]
        self.assertEqual(history["repository"], "")
        self.assertEqual(history["revision"], "a" * 40)

    def test_missing_task_declaration_retains_values_without_a_fabricated_context(self):
        def missing(snapshot, suite):
            suite['tasks'] = [task for task in suite['tasks'] if task['id'] != 'baseline-task']
        analysis = analyze(self.capture(change=missing))
        item = next(item for item in analysis['series'] if item['task'] == 'baseline-task' and item['metric'] == 'completion_ns')
        self.assertEqual(item['median'], 20)
        self.assertEqual(item['count'], 3)
        self.assertIn('task declaration', item['history']['reason'])
        self.assertIsNone(item['history']['revision'])

    def test_changing_only_subject_revision_joins_across_captures(self):
        a = self.first(self.capture())
        b = self.first(self.capture("b" * 40, change=lambda snap, _: snap["host"].update(load_average_end=[99, 99, 99])))
        self.assertEqual(a["history"]["context"], b["history"]["context"])
        self.assertNotEqual(a["history"]["evidence"], b["history"]["evidence"])
        self.assertEqual(b["history"]["context"]["runtime"][0]["environment"]["BENCH_CASE_FILE"], "{input:case}")

    def test_composed_packages_resolve_inner_subjects_and_original_task_roles(self):
        analysis = analyze(self.capture(paired=True))
        a, b = [item for item in analysis["series"] if item["metric"] == "completion_ns"]
        self.assertEqual(a["history"]["context"], b["history"]["context"])
        self.assertEqual([item["history"]["revision"] for item in (a, b)], ["a" * 40, "b" * 40])
        self.assertEqual([item["history"]["evidence"]["variant"] for item in (a, b)], ["parent", "candidate"])
        self.assertEqual(a["history"]["evidence"]["original_task"], "generate")
        self.assertEqual(a["history"]["evidence"]["original_variant"], "native")

    def test_workdir_descendants_normalize_across_repeats(self):
        def workdir(snapshot, suite):
            for task in suite["tasks"]:
                task["argv"] += ["-s", "{workdir}/state", "{workdir}/card.toml"]
            for record in snapshot["records"]:
                work = (f"/tmp/stage-{snapshot['id']}/tasks/{record['task']}/"
                        f"{record['phase']}-{record['repeat']:04d}/work")
                record["command"] += ["-s", work + "/state", work + "/card.toml"]
                record["command_files_sha256"][work + "/card.toml"] = "6" * 64
        a = self.first(self.capture(change=workdir))["history"]
        b = self.first(self.capture("b" * 40, change=workdir))["history"]
        self.assertEqual(a["reason"], "")
        self.assertEqual(a["context"], b["context"])
        runtime = a["context"]["runtime"]
        self.assertEqual(len(runtime), 1)
        self.assertEqual(runtime[0]["command"][-3:], ["-s", "{workdir}/state", "{workdir}/card.toml"])
        self.assertEqual(runtime[0]["command_files"], {"{workdir}/card.toml": "6" * 64})

    def test_workdir_paths_normalize_inside_search_paths_and_options(self):
        task = {"id": "generate", "inputs": {}, "tool_ids": []}
        record = {"phase": "measure", "repeat": 3, "inputs_sha256": {}}
        work = "/tmp/.capture.unsealed-x1y2/tasks/generate/measure-0003/work"
        for value, expected in (
                ("/opt/tools:" + work + "/bin", "/opt/tools:{workdir}/bin"),
                ("--state=" + work + "/state", "--state={workdir}/state"),
                (work, "{workdir}"),
                (work + "/state:" + work + "/cache", "{workdir}/state:{workdir}/cache"),
                # Other samples' and similarly named directories are left alone.
                (work + "-old/state", work + "-old/state"),
                ("/opt/tasks/generate/measure-0004/work", "/opt/tasks/generate/measure-0004/work")):
            with self.subTest(value=value):
                self.assertEqual(history_context._runtime_value(value, task, record, {}, "", ""), expected)

    def test_workdir_with_spaces_normalizes_without_splitting_its_root(self):
        # A capture destination under `/tmp/perf runs/`: the staging root is
        # recovered exactly from the sample's own expanded `{workdir}` template.
        work = "/tmp/perf runs/work/.capture.unsealed-x1y2/tasks/generate/measure-0003/work"
        task = {"id": "generate", "inputs": {}, "tool_ids": [], "argv": ["run", "--state={workdir}/state"],
                "environment": {"PATH": "/opt/tools:{workdir}/bin"}}
        record = {"phase": "measure", "repeat": 3, "inputs_sha256": {}, "command": ["run", "--state=" + work + "/state"],
                  "environment": {"PATH": "/opt/tools:" + work + "/bin"}}
        for value, expected in (
                (work, "{workdir}"),
                (work + "/state", "{workdir}/state"),
                ("--state=" + work + "/state", "--state={workdir}/state"),
                ("/opt/tools:" + work + "/bin", "/opt/tools:{workdir}/bin"),
                (work + "/a " + work + "/b", "{workdir}/a {workdir}/b"),
                (work + "-old/state", work + "-old/state"),
                ("/tmp/perf runs/work/other/tasks/generate/measure-0003/work",
                 "/tmp/perf runs/work/other/tasks/generate/measure-0003/work"),
                # Once the exact root is known, no generic root stands in.
                ("/opt/other/tasks/generate/measure-0003/work",
                 "/opt/other/tasks/generate/measure-0003/work"),
                ("/opt/tools:/opt/other/tasks/generate/measure-0003/work/bin",
                 "/opt/tools:/opt/other/tasks/generate/measure-0003/work/bin")):
            with self.subTest(value=value):
                self.assertEqual(history_context._runtime_value(value, task, record, {}, "", ""), expected)
        # The staged input directory's root is recovered the same way.
        task = {"id": "generate", "inputs": {"case": "case.json"}, "tool_ids": [], "argv": ["run", "{input:case}"]}
        stage = "/tmp/perf runs/work/.capture.unsealed-x1y2"
        record = {"phase": "measure", "repeat": 3, "inputs_sha256": {"case": "c" * 64},
                  "command": ["run", stage + "/tasks/generate/inputs/case"]}
        self.assertEqual(history_context._runtime_value(work + "/case.json", task, record, {}, "", ""),
                         "{workdir}/case.json")

    def test_workdir_search_paths_join_across_captures(self):
        def search_path(snapshot, suite):
            for task in suite["tasks"]:
                task["environment"]["PATH"] = "/opt/tools:{workdir}/bin"
                task["argv"].append("--state={workdir}/state")
            for record in snapshot["records"]:
                work = (f"/tmp/stage-{snapshot['id']}/tasks/{record['task']}/"
                        f"{record['phase']}-{record['repeat']:04d}/work")
                record["environment"]["PATH"] = "/opt/tools:" + work + "/bin"
                record["command"].append("--state=" + work + "/state")
        a = self.first(self.capture(change=search_path))["history"]
        b = self.first(self.capture("b" * 40, change=search_path))["history"]
        self.assertEqual(a["reason"], "")
        self.assertEqual(a["context"], b["context"])
        runtime = a["context"]["runtime"]
        self.assertEqual(len(runtime), 1)
        self.assertEqual(runtime[0]["environment"]["PATH"], "/opt/tools:{workdir}/bin")
        self.assertEqual(runtime[0]["command"][-1], "--state={workdir}/state")

    def test_executed_validator_files_are_part_of_the_history_context(self):
        def validator(digest):
            def change(snapshot, suite):
                for task in suite["tasks"]:
                    task["validation_command"] = task["argv"] + ["{suite_dir}/validate.py"]
                for record in snapshot["records"]:
                    if record["phase"] == "validation":
                        path = "/tmp/package-" + snapshot["id"] + "/validate.py"
                        record["command"].append(path)
                        record["command_files_sha256"][path] = digest
            return change
        a = self.first(self.capture(change=validator("7" * 64)))["history"]
        b = self.first(self.capture("b" * 40, change=validator("7" * 64)))["history"]
        c = self.first(self.capture("b" * 40, change=validator("8" * 64)))["history"]
        self.assertEqual(a["reason"], "")
        self.assertEqual(a["context"], b["context"])
        self.assertNotEqual(a["context"], c["context"])
        self.assertEqual(a["context"]["validation"][0]["command"][-1], "{suite_dir}/validate.py")
        self.assertEqual(a["context"]["validation"][0]["command_files"], {"{suite_dir}/validate.py": "7" * 64})

    def test_revision_pairs_require_an_identical_fixed_harness(self):
        def completion(change=None):
            analysis = analyze(self.capture(paired=True, change=change), baseline="parent")
            return next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        self.assertEqual(completion()["status"], "comparable")
        def flag(snapshot, suite):
            suite["tasks"][1]["argv"].append("--no-save-state")
        def validator(snapshot, suite):
            receipt = snapshot["provenance"]["nix_build"]["build"]["variants"]["candidate"]["receipt"]
            receipt["comparison_context"]["harness_sha256"] = "9" * 64
        def threads(snapshot, suite):
            suite["tasks"][1]["environment"]["RAYON_NUM_THREADS"] = "8"
        def profile(snapshot, suite):
            receipt = snapshot["provenance"]["nix_build"]["build"]["variants"]["candidate"]["receipt"]
            receipt["build"]["profile"] = {"opt_level": 1, "lto": "thin"}
        def renamed(snapshot, suite):
            # A renamed original variant is still the same original task.
            variant = snapshot["provenance"]["nix_build"]["build"]["variants"]["candidate"]
            variant["original_task_variants"]["generate"] = "native-v2"
            variant["receipt"]["build"]["profile"] = {"opt_level": 1, "lto": "thin"}
        def executed(snapshot, suite):
            # The validator that ran changed while every receipt still agrees.
            for record in snapshot["records"]:
                if record["task"] == "candidate.generate" and record["phase"] == "validation":
                    record["command"].append("/tmp/package/validate.py")
                    record["command_files_sha256"]["/tmp/package/validate.py"] = "9" * 64
            for record in snapshot["records"]:
                if record["task"] == "parent.generate" and record["phase"] == "validation":
                    record["command"].append("/tmp/package/validate.py")
                    record["command_files_sha256"]["/tmp/package/validate.py"] = "8" * 64
        def timed_script(snapshot, suite):
            # A timed `{suite_dir}/...` script changed after assembly while
            # its validator, receipts and declarations still agree.
            for task in suite["tasks"]:
                task["argv"].insert(1, "{suite_dir}/variants/" + task["variant"] + "/driver.py")
            for record in snapshot["records"]:
                label = record["task"].split(".")[0]
                path = "/tmp/assembled/variants/" + label + "/driver.py"
                record["command"].insert(1, path)
                record["command_files_sha256"][path] = ("9" if label == "candidate" else "8") * 64
        for mutate, field in ((flag, "declaration"), (validator, "comparison_context"),
                              (threads, "declaration"), (profile, "build"),
                              (renamed, "implementation"), (executed, "validation"),
                              (timed_script, "command_files")):
            with self.subTest(change=mutate.__name__):
                pair = completion(mutate)
                self.assertEqual(pair["status"], "suppressed")
                self.assertTrue(any("Fixed harness" in reason and field in reason for reason in pair["reasons"]))
                self.assertEqual(pair["pairs"], [])

    def test_identical_timed_scripts_keep_revision_pairs_comparable(self):
        def timed_script(snapshot, suite):
            for task in suite["tasks"]:
                task["argv"].insert(1, "{suite_dir}/variants/" + task["variant"] + "/driver.py")
            for record in snapshot["records"]:
                path = "/tmp/assembled/variants/" + record["task"].split(".")[0] + "/driver.py"
                record["command"].insert(1, path)
                record["command_files_sha256"][path] = "8" * 64
        analysis = analyze(self.capture(paired=True, change=timed_script), baseline="parent")
        pair = next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        self.assertEqual(pair["status"], "comparable", pair["reasons"])
        history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
        self.assertEqual(history["context"]["runtime"][0]["command_files"], {"{suite_dir}/driver.py": "8" * 64})

    def test_packaged_revisions_without_receipt_mapping_fail_closed(self):
        def completion(change):
            analysis = analyze(self.capture(paired=True, change=change), baseline="parent")
            return next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        def unmapped(snapshot, suite):
            # The candidate's mapping is dropped and its build profile changed.
            variant = snapshot["provenance"]["nix_build"]["build"]["variants"]["candidate"]
            variant.pop("original_task_variants")
            variant["receipt"]["build"]["profile"] = {"opt_level": 1, "lto": "thin"}
        def emptied(snapshot, suite):
            snapshot["provenance"]["nix_build"]["build"]["variants"]["candidate"]["original_task_variants"] = {}
        def unassembled(snapshot, suite):
            # Without the variants map, the assembly marker still identifies it.
            snapshot["provenance"]["nix_build"]["build"].pop("variants")
        for mutate in (unmapped, emptied, unassembled):
            with self.subTest(change=mutate.__name__):
                pair = completion(mutate)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(pair["pairs"], [])
                self.assertTrue(any("cannot be verified" in reason and "unambiguous" in reason
                                    for reason in pair["reasons"]), pair["reasons"])

    def test_packaged_revisions_with_unverified_executables_fail_closed(self):
        def completion(change=None):
            analysis = analyze(self.capture(paired=True, change=change), baseline="parent")
            return next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        def measured(snapshot, suite):
            # One candidate measurement ran different executable bytes while
            # its receipt, bindings and every fixed-harness field still agree.
            record = next(record for record in snapshot["records"]
                          if record["task"] == "candidate.generate" and record["phase"] == "measure")
            path = record["command"][0]
            record["command_files_sha256"][path] = "9" * 64
        def validated(snapshot, suite):
            record = next(record for record in snapshot["records"]
                          if record["task"] == "parent.generate" and record["phase"] == "validation")
            record["command_files_sha256"][record["command"][0]] = "9" * 64
        for mutate, side, message in (
                (measured, "candidate", "Measured command content differs from its Nix executable receipt."),
                (validated, "baseline", "Validation command content differs from its Nix executable receipt.")):
            with self.subTest(change=mutate.__name__):
                pair = completion(mutate)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(pair["pairs"], [])
                self.assertTrue(any("fail verification against their Nix receipts" in reason
                                    and side + ": " + message in reason for reason in pair["reasons"]),
                                pair["reasons"])
                # The fixed harness itself is unchanged: only the gate rejects it.
                self.assertFalse(any("Fixed harness" in reason for reason in pair["reasons"]), pair["reasons"])

    def test_packaged_revisions_with_missing_executable_evidence_fail_closed(self):
        def completion(change=None):
            analysis = analyze(self.capture(paired=True, change=change), baseline="parent")
            return next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        def records(snapshot, task, phase):
            return [record for record in snapshot["records"] if record["task"] == task and record["phase"] == phase]
        def validator_only(snapshot, suite):
            # The candidate's built driver digest is dropped from its
            # validation evidence while the validator script's is retained.
            for task in suite["tasks"]:
                task["validation_command"] = task["argv"] + ["{suite_dir}/validate.py"]
            for record in snapshot["records"]:
                if record["phase"] == "validation":
                    record["command"].append("/tmp/package/validate.py")
                    record["command_files_sha256"]["/tmp/package/validate.py"] = "7" * 64
            for record in records(snapshot, "candidate.generate", "validation"):
                del record["command_files_sha256"][record["command"][0]]
        def runner_validator(snapshot, suite, argument):
            # The runner's `{python}` validator, with its own valid digest,
            # names the built driver only as a secondary argument.
            for task in suite["tasks"]:
                task["validation_command"] = ["{python}", "{suite_dir}/validate.py", *argument(task["argv"][0])]
            for record in snapshot["records"]:
                if record["phase"] == "validation":
                    driver = record["command"][0]
                    record["command"] = [RUNNER_PYTHON, "/tmp/package/validate.py", *argument(driver)]
                    record["command_files_sha256"] = {RUNNER_PYTHON: RUNNER_PYTHON_SHA256,
                                                      "/tmp/package/validate.py": "7" * 64,
                                                      driver: record["command_files_sha256"][driver]}
            for record in records(snapshot, "candidate.generate", "validation"):
                del record["command_files_sha256"][snapshot["tools"]["candidate.driver"]["tool_path"]]
        def validator_named(snapshot, suite):
            runner_validator(snapshot, suite, lambda driver: ["--binary", driver])
        def validator_embedded(snapshot, suite):
            # `--reference={tool:...}` names the built driver inside one argument.
            runner_validator(snapshot, suite, lambda driver: ["--reference=" + driver])
        def validator_embedded_path(snapshot, suite):
            # The suite declares the built driver's expanded path after `=`.
            runner_validator(snapshot, suite, lambda driver: ["--reference=" + driver])
            for task in suite["tasks"]:
                task["validation_command"][-1] = "--reference=" + snapshot["tools"][task["tool_ids"][0]]["tool_path"]
        def validator_placeholder(snapshot, suite):
            # `@` ends no path, so only the declared `{tool:...}` template, and
            # not the expanded argument, identifies the built driver.
            runner_validator(snapshot, suite, lambda driver: ["--reference@" + driver])
        def validation_map(snapshot, suite):
            for record in records(snapshot, "parent.generate", "validation"):
                del record["command_files_sha256"]
        def validation_invalid(snapshot, suite):
            for record in records(snapshot, "candidate.generate", "validation"):
                record["command_files_sha256"] = "unavailable"
        def measurement_map(snapshot, suite):
            # One candidate repeat lacks its entire file content evidence,
            # while the other repeats still establish an unchanged harness.
            del records(snapshot, "candidate.generate", "measure")[0]["command_files_sha256"]
        def measurement_invalid(snapshot, suite):
            records(snapshot, "parent.generate", "measure")[-1]["command_files_sha256"] = ["unavailable"]
        def measurement_empty(snapshot, suite):
            records(snapshot, "candidate.generate", "measure")[1]["command_files_sha256"] = {}
        for mutate, side, message in (
                (validator_only, "candidate", "The validation command lacks its actual executable content hash."),
                (validator_only, "candidate",
                 "The validation command lacks the content hash of a Nix-built executable it names."),
                (validator_named, "candidate",
                 "The validation command lacks the content hash of a Nix-built executable it names."),
                (validator_embedded, "candidate",
                 "The validation command lacks the content hash of a Nix-built executable it names."),
                (validator_embedded_path, "candidate",
                 "The validation command lacks the content hash of a Nix-built executable it names."),
                (validator_placeholder, "candidate",
                 "The validation command lacks the content hash of a Nix-built executable it names."),
                (validation_map, "baseline", "A validation command lacks its executed command or file content evidence."),
                (validation_invalid, "candidate",
                 "A validation command lacks its executed command or file content evidence."),
                (measurement_map, "candidate", "A measured command lacks its executed command or file content evidence."),
                (measurement_invalid, "baseline",
                 "A measured command lacks its executed command or file content evidence."),
                (measurement_empty, "candidate", "The measured command lacks its actual executable content hash.")):
            with self.subTest(change=mutate.__name__, message=message):
                pair = completion(mutate)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(pair["pairs"], [])
                self.assertTrue(any("fail verification against their Nix receipts" in reason
                                    and side + ": " in reason and message in reason.split(side + ": ", 1)[1]
                                    for reason in pair["reasons"]), pair["reasons"])
                if mutate in (validator_named, validator_embedded, validator_embedded_path, validator_placeholder):
                    # Only the secondary executable fails: the program is verified.
                    self.assertFalse(any("actual executable content hash" in reason
                                         or "program is not an executable" in reason
                                         for reason in pair["reasons"]), pair["reasons"])
        # Identical validator evidence that retains every built digest pairs.
        def complete(snapshot, suite):
            for task in suite["tasks"]:
                task["validation_command"] = task["argv"] + ["{suite_dir}/validate.py"]
            for record in snapshot["records"]:
                if record["phase"] == "validation":
                    record["command"].append("/tmp/package/validate.py")
                    record["command_files_sha256"]["/tmp/package/validate.py"] = "7" * 64
        self.assertEqual(completion(complete)["status"], "comparable", completion(complete)["reasons"])

    def test_packaged_revisions_repinned_to_one_replacement_binary_fail_closed(self):
        def repinned(snapshot, suite):
            # Both variants run the same replacement binary while retaining
            # their original receipts, so their actual file hashes agree.
            replacement = {"path": "/nix/store/replacement-driver/bin/driver", "sha256": "6" * 64}
            for name in list(snapshot["tools"]):
                original = snapshot["tools"][name]["tool_path"]
                snapshot["tools"][name].update(replacement, tool_path=replacement["path"])
                suite["tools"][name].update(replacement)
                for record in snapshot["records"]:
                    if record["command"][0] == original:
                        record["command"][0] = replacement["path"]
                        record["command_files_sha256"] = {replacement["path"]: replacement["sha256"]}
        analysis = analyze(self.capture(paired=True, change=repinned), baseline="parent")
        pair = next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        self.assertEqual(pair["status"], "suppressed")
        self.assertEqual(pair["pairs"], [])
        for side in ("baseline", "candidate"):
            self.assertTrue(any("fail verification against their Nix receipts" in reason
                                and side + ": A task executable binding does not match its Nix receipt executable."
                                in reason for reason in pair["reasons"]), pair["reasons"])
        # The fixed harness of the replacement binary itself is identical.
        self.assertFalse(any("Fixed harness" in reason for reason in pair["reasons"]), pair["reasons"])
        history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
        self.assertIn("A task executable binding does not match its Nix receipt executable.",
                      history["evidence"]["executable_verification"])

    def test_samples_missing_other_metadata_still_verify_their_executables(self):
        def completion(change):
            analysis = analyze(self.capture(paired=True, change=change), baseline="parent")
            return next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        def measured(snapshot, suite):
            # One candidate repeat lacks its CPU affinity and ran different
            # bytes, while the other repeats establish an unchanged harness.
            record = next(record for record in snapshot["records"]
                          if record["task"] == "candidate.generate" and record["phase"] == "measure")
            del record["cpu"]
            record["command_files_sha256"][record["command"][0]] = "9" * 64
        def validated(snapshot, suite):
            record = next(record for record in snapshot["records"]
                          if record["task"] == "parent.generate" and record["phase"] == "validation")
            record["environment"] = None
            record["command_files_sha256"][record["command"][0]] = "9" * 64
        for mutate, side, message in (
                (measured, "candidate", "Measured command content differs from its Nix executable receipt."),
                (validated, "baseline", "Validation command content differs from its Nix executable receipt.")):
            with self.subTest(change=mutate.__name__):
                pair = completion(mutate)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(pair["pairs"], [])
                self.assertTrue(any("fail verification against their Nix receipts" in reason
                                    and side + ": " in reason and message in reason.split(side + ": ", 1)[1]
                                    for reason in pair["reasons"]), pair["reasons"])

    def test_explicit_null_executable_declarations_fail_closed(self):
        def repinned(snapshot, suite):
            # Both variants run one replacement binary and declare their
            # executables as an explicit null rather than omitting them.
            replacement = {"path": "/nix/store/replacement-driver/bin/driver", "sha256": "6" * 64}
            for variant in snapshot["provenance"]["nix_build"]["build"]["variants"].values():
                variant["receipt"]["build"]["executables"] = None
            for name in list(snapshot["tools"]):
                original = snapshot["tools"][name]["tool_path"]
                snapshot["tools"][name].update(replacement, tool_path=replacement["path"])
                suite["tools"][name].update(replacement)
                for record in snapshot["records"]:
                    if record["command"][0] == original:
                        record["command"][0] = replacement["path"]
                        record["command_files_sha256"] = {replacement["path"]: replacement["sha256"]}
        analysis = analyze(self.capture(paired=True, change=repinned), baseline="parent")
        pair = next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
        self.assertEqual(pair["status"], "suppressed")
        self.assertEqual(pair["pairs"], [])
        for side in ("baseline", "candidate"):
            self.assertTrue(any("fail verification against their Nix receipts" in reason
                                and side + ": The Nix receipt's executable declaration is malformed." in reason
                                for reason in pair["reasons"]), pair["reasons"])
        history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
        self.assertIn("The Nix receipt's executable declaration is malformed.",
                      history["evidence"]["executable_verification"])

    def test_runner_python_validators_keep_verified_revision_pairs_comparable(self):
        # Modeled on nix/generation-suite.py: the runner's `{python}` runs a
        # suite validator naming the receipt-declared driver as `{tool:...}`.
        def completion(change=None):
            def generation(snapshot, suite):
                for task in suite["tasks"]:
                    task["validation_command"] = ["{python}", "{suite_dir}/validate.py", "--contract", "count",
                                                  "--binary", task["argv"][0], "--engine", "native"]
                for record in snapshot["records"]:
                    if record["phase"] == "validation":
                        driver = record["command"][0]
                        script = "/tmp/assembled/variants/" + record["task"].split(".")[0] + "/validate.py"
                        record["command"] = [RUNNER_PYTHON, script, "--contract", "count",
                                             "--binary", driver, "--engine", "native"]
                        record["command_files_sha256"] = {RUNNER_PYTHON: RUNNER_PYTHON_SHA256, script: "7" * 64,
                                                          driver: record["command_files_sha256"][driver]}
                if change:
                    change(snapshot, suite)
            analysis = analyze(self.capture(paired=True, change=generation), baseline="parent")
            pair = next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
            history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
            return pair, history
        def validation(snapshot, task):
            return [record for record in snapshot["records"] if record["task"] == task and record["phase"] == "validation"]
        pair, history = completion()
        self.assertEqual(pair["status"], "comparable", pair["reasons"])
        self.assertEqual(history["evidence"]["executable_verification"], [])
        # The interpreter's content also stays part of the fixed harness.
        self.assertEqual(history["context"]["validation"][0]["command_files"],
                         {RUNNER_PYTHON: RUNNER_PYTHON_SHA256, "{suite_dir}/validate.py": "7" * 64})
        def interpreter(snapshot, suite):
            for record in validation(snapshot, "candidate.generate"):
                record["command_files_sha256"][RUNNER_PYTHON] = "4" * 64
        def unhashed(snapshot, suite):
            for record in validation(snapshot, "candidate.generate"):
                del record["command_files_sha256"][RUNNER_PYTHON]
        def driver(snapshot, suite):
            for record in validation(snapshot, "candidate.generate"):
                record["command_files_sha256"][record["command"][5]] = "9" * 64
        def unhashed_driver(snapshot, suite):
            for record in validation(snapshot, "candidate.generate"):
                del record["command_files_sha256"][record["command"][5]]
        for mutate, message in (
                (interpreter, "The validation program is not the Python interpreter its capture host records."),
                (unhashed, "The validation command lacks its actual executable content hash."),
                (driver, "Validation command content differs from its Nix executable receipt."),
                (unhashed_driver, "The validation command lacks the content hash of a Nix-built executable it names.")):
            with self.subTest(change=mutate.__name__):
                pair, _ = completion(mutate)
                self.assertEqual(pair["status"], "suppressed")
                self.assertTrue(any("fail verification against their Nix receipts" in reason
                                    and "candidate: " in reason and message in reason
                                    for reason in pair["reasons"]), pair["reasons"])

        # Both variants declare `{python}` but identically execute something the
        # capture's host evidence contradicts or does not record.
        def replaced(path, digest):
            def change(snapshot, suite):
                for record in snapshot["records"]:
                    if record["phase"] == "validation":
                        record["command"][0] = path
                        del record["command_files_sha256"][RUNNER_PYTHON]
                        record["command_files_sha256"][path] = digest
            return change
        def unrecorded(key):
            return lambda snapshot, suite: snapshot["host"].pop(key)
        replacement = "/nix/store/replacement-python/bin/python3"
        for name, mutate in (("binary", replaced(replacement, "6" * 64)),
                             ("path", replaced(replacement, RUNNER_PYTHON_SHA256)),
                             ("content", replaced(RUNNER_PYTHON, "6" * 64)),
                             ("unrecorded path", unrecorded("python_executable")),
                             ("unrecorded content", unrecorded("python_sha256"))):
            with self.subTest(interpreter=name):
                pair, history = completion(mutate)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(pair["pairs"], [])
                message = "The validation program is not the Python interpreter its capture host records."
                self.assertEqual(history["evidence"]["executable_verification"], [message])
                for side in ("baseline: ", "candidate: "):
                    self.assertTrue(any(side + message in reason for reason in pair["reasons"]), pair["reasons"])

    def test_tools_supplied_by_another_task_are_verified_where_they_are_named(self):
        # The runner expands `{tool:...}` from the bindings of every selected
        # task, so a validator can name a helper that only another one declares.
        def completion(argument="{}", *, hashed=True, declared=True, literal=False, digests=("6", "6")):
            def shared(snapshot, suite):
                variants = snapshot["provenance"]["nix_build"]["build"]["variants"]
                for label, digit in zip(("parent", "candidate"), digests):
                    helper = {"path": "/nix/store/" + digit * 8 + "-helper/bin/helper", "sha256": digit * 64}
                    if declared:
                        variants[label]["receipt"]["build"]["executables"]["helper"] = helper
                    name = label + ".helper"
                    suite["tools"][name] = {"kind": "executable", "version": "helper 1", **helper}
                    snapshot["tools"][name] = {"kind": "executable", "tool_path": helper["path"], **helper}
                    task = next(task for task in suite["tasks"] if task["id"] == label + ".generate")
                    suite["tasks"].append({**copy.deepcopy(task), "id": label + ".assist", "case": "assist",
                                           "tool_ids": [*task["tool_ids"], name]})
                    variants[label]["original_task_variants"]["assist"] = "native"
                    named = helper["path"] if literal else "{tool:" + name + "}"
                    task["validation_command"] = [*task["argv"], argument.format(named)]
                    for record in snapshot["records"]:
                        if record["task"] == task["id"] and record["phase"] == "validation":
                            record["command"].append(argument.format(helper["path"]))
                            if hashed:
                                record["command_files_sha256"][helper["path"]] = helper["sha256"]
            analysis = analyze(self.capture(paired=True, change=shared), baseline="parent")
            pair = next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
            history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
            return pair, history
        pair, history = completion()
        self.assertEqual(pair["status"], "comparable", pair["reasons"])
        self.assertEqual(history["reason"], "")
        self.assertEqual(history["context"]["validation"][0]["command"][-1], "{tool:helper}")
        unhashed = "The validation command lacks the content hash of a Nix-built executable it names."
        unbound = "The validation command names a tool that is not bound to its Nix receipt."
        for name, options, message in (
                ("whole", {"hashed": False}, unhashed),
                ("embedded", {"argument": "--reference={}", "hashed": False}, unhashed),
                ("placeholder only", {"argument": "--reference@{}", "hashed": False}, unhashed),
                ("expanded path", {"argument": "--reference={}", "hashed": False, "literal": True}, unhashed),
                ("undeclared", {"declared": False}, unbound),
                ("undeclared and unhashed", {"argument": "--reference={}", "hashed": False, "declared": False}, unbound)):
            with self.subTest(helper=name):
                pair, history = completion(**options)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(pair["pairs"], [])
                self.assertIn(message, history["evidence"]["executable_verification"])
                for side in ("baseline: ", "candidate: "):
                    self.assertTrue(any(side in reason and message in reason.split(side, 1)[1]
                                        for reason in pair["reasons"]), pair["reasons"])
        # A helper outside the compiled adapter stays fixed between revisions.
        pair, history = completion(digests=("6", "8"))
        self.assertEqual(history["evidence"]["executable_verification"], [])
        self.assertEqual(pair["status"], "suppressed")
        self.assertTrue(any("Fixed harness" in reason and "fixed_executables" in reason
                            for reason in pair["reasons"]), pair["reasons"])

    def test_literal_receipt_executables_are_verified_when_no_selected_task_binds_them(self):
        # The receipt declares the helper, but the task declaring it was not
        # selected, so the capture retains no binding: only its literal path.
        path, digest = "/nix/store/shared-helper/bin/helper", "6" * 64
        def completion(argument, *, found=None, bound_path=None, declared=digest):
            def unselected(snapshot, suite):
                variants = snapshot["provenance"]["nix_build"]["build"]["variants"]
                for label, variant in variants.items():
                    helper = {"path": path, "sha256": declared}
                    variant["receipt"]["build"]["executables"]["helper"] = helper
                    if bound_path:
                        name = label + ".helper"
                        suite["tools"][name] = {"kind": "executable", "version": "helper 1", **helper}
                        snapshot["tools"][name] = {"kind": "executable", "tool_path": bound_path, **helper}
                for task in suite["tasks"]:
                    task["validation_command"] = [*task["argv"], argument]
                for record in snapshot["records"]:
                    if record["phase"] == "validation":
                        record["command"].append(argument)
                        if found:
                            record["command_files_sha256"][bound_path or path] = found
            capture = self.capture(paired=True, change=unselected)
            self.assertEqual(any(name.endswith("helper") for name in load(capture)["tools"]), bool(bound_path))
            analysis = analyze(capture, baseline="parent")
            pair = next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
            history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
            return pair, history
        unhashed = "The validation command lacks the content hash of a Nix-built executable it names."
        differs = "Validation command content differs from its Nix executable receipt."
        for name, argument, found, message in (
                ("embedded and unhashed", "--reference=" + path, None, unhashed),
                ("whole and unhashed", path, None, unhashed),
                ("embedded with other content", "--reference=" + path, "9" * 64, differs),
                ("whole with other content", path, "9" * 64, differs),
                ("attached and unhashed", "-r" + path, None, unhashed),
                ("attached with other content", "-r" + path, "9" * 64, differs),
                ("attached before a path boundary", "-r" + path + "/data", None, unhashed),
                # Equal digests are evidence only when they are actual hashes.
                ("matching invalid digests", path, ("invalid", "invalid"), differs),
                ("embedded with matching invalid digests", "--reference=" + path, ("invalid", "invalid"), differs),
                ("invalid receipt digest", path, ("invalid", digest), differs),
                ("invalid command digest", path, (digest, "invalid"), differs)):
            with self.subTest(helper=name):
                declared, found = found if isinstance(found, tuple) else (digest, found)
                pair, history = completion(argument, found=found, declared=declared)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(pair["pairs"], [])
                self.assertEqual(history["evidence"]["executable_verification"], [message])
                for side in ("baseline: ", "candidate: "):
                    self.assertTrue(any(side in reason and message in reason.split(side, 1)[1]
                                        for reason in pair["reasons"]), pair["reasons"])
        # Verified content stays comparable, held fixed by its literal path, and
        # is found under the resolved path when a retained binding records one.
        for bound_path in (None, "/nix/store/shared-helper/bin/helper-1.0"):
            for argument in (path, "--reference=" + path, "-r" + path):
                with self.subTest(bound_path=bound_path, argument=argument):
                    pair, history = completion(argument, found=digest, bound_path=bound_path)
                    self.assertEqual(pair["status"], "comparable", pair["reasons"])
                    self.assertEqual(history["reason"], "")
                    self.assertEqual(history["evidence"]["executable_verification"], [])
                    self.assertEqual(history["context"]["validation"][0]["command_files"],
                                     {bound_path or path: digest})
        # A longer filename that merely starts with the path is another file.
        for suffix in ("2", "-1.0", ".sh", "_debug", "++"):
            for option in ("", "-r", "--reference="):
                with self.subTest(option=option, suffix=suffix):
                    pair, history = completion(option + path + suffix)
                    self.assertEqual(pair["status"], "comparable", pair["reasons"])
                    self.assertEqual(history["evidence"]["executable_verification"], [])

    def test_environment_overrides_replace_the_tools_a_task_names(self):
        def completion(overrides, value):
            def environment(snapshot, suite):
                snapshot["provenance"]["explicit_environment"] = overrides
                for task in suite["tasks"]:
                    name = task["id"].split(".")[0] + ".helper"
                    # Declared by the suite, but by no selected task, so unbound.
                    suite["tools"][name] = {"kind": "executable", "version": "helper 1",
                                            "path": "/nix/store/shared-helper/bin/helper", "sha256": "6" * 64}
                    task["environment"]["HELPER"] = "{tool:" + name + "}"
                for record in snapshot["records"]:
                    record["environment"]["HELPER"] = value
            analysis = analyze(self.capture(paired=True, change=environment), baseline="parent")
            pair = next(pair for pair in analysis["comparisons"] if pair["metric"] == "completion_ns")
            history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
            return pair, history
        pair, history = completion({"HELPER": "disabled"}, "disabled")
        self.assertEqual(pair["status"], "comparable", pair["reasons"])
        self.assertEqual(history["reason"], "")
        self.assertEqual(history["evidence"]["executable_verification"], [])
        # Without that override, or when one names a tool itself, it is required.
        helper = "/nix/store/shared-helper/bin/helper"
        for overrides in ({}, {"OTHER": "disabled"}, {"HELPER": "{tool:other}"}):
            with self.subTest(overrides=overrides):
                pair, history = completion(overrides, helper)
                self.assertEqual(pair["status"], "suppressed")
                self.assertEqual(history["evidence"]["executable_verification"],
                                 ["A task executable binding does not match its Nix receipt executable."])

    def test_tools_undeclared_by_a_receipt_without_executables_stay_in_the_fixed_harness(self):
        def undeclared(snapshot, suite):
            for variant in snapshot["provenance"]["nix_build"]["build"]["variants"].values():
                del variant["receipt"]["build"]["executables"]
        analysis = analyze(self.capture(paired=True, change=undeclared), baseline="parent")
        history = next(item for item in analysis["series"] if item["metric"] == "completion_ns")["history"]
        self.assertEqual(history["evidence"]["executable_verification"], [])
        self.assertIn("Measured executable bindings do not match the retained Nix receipt.", history["reason"])
        self.assertEqual(history["context"]["runtime"][0]["command_files"],
                         {"{tool:driver}": history["evidence"]["runtime_records"][0]["command_files_sha256"][
                             history["evidence"]["runtime_records"][0]["command"][0]]})

    def test_fixed_sources_build_harness_metric_and_actual_runtime_changes_split(self):
        reference = self.first(self.capture())["history"]["context"]
        def dependency(snap, suite):
            snap["provenance"]["nix_build"]["sources"]["symbolica"]["revision"] = "9" * 40
        def harness(snap, suite):
            snap["provenance"]["nix_build"]["comparison_context"]["adapter_sha256"] = "4" * 64
        def profile(snap, suite):
            snap["provenance"]["nix_build"]["build"]["profile"]["opt_level"] = 2
        def toolchain(snap, suite):
            snap["provenance"]["nix_build"]["build"]["toolchain"]["path"] += "-changed"
        def controller(snap, suite):
            snap["provenance"]["controller_source_sha256"] = "4" * 64
        def hardware(snap, suite):
            snap["host"]["cpu"] = "different CPU"
        def threads(snap, suite):
            for record in snap["records"]:
                record["environment"]["RAYON_NUM_THREADS"] = "8"
        def affinity(snap, suite):
            for record in snap["records"]:
                record["cpu"] = 3
        def overrides(snap, suite):
            snap["provenance"]["explicit_environment"] = {"OTHER_CONTROL": "1"}
        def boundary(snap, suite):
            snap["metrics"]["completion_ns"]["result_field"] = "different_region_ns"
            suite["metrics"] = copy.deepcopy(snap["metrics"])
        def declaration(snap, suite):
            suite["tasks"][0]["argv"].append("different-operation")
        def implementation(snap, suite):
            suite["tasks"][0]["variant"] = "different-algorithm"
        def contract(snap, suite):
            snap["contracts"]["full"]["included"].append("additional-operation")
            suite["contracts"] = copy.deepcopy(snap["contracts"])
        def workload(snap, suite):
            for record in snap["records"]:
                record["inputs_sha256"]["case"] = "5" * 64
        def capture(snap, suite):
            snap["provenance"]["nix_build"]["comparison_context"]["capture_mode"] = "callgrind"
        def semantic_output(snap, suite):
            for record in snap["records"]:
                record["result"]["output"] = "different-diagrams"
        for mutate in (dependency, harness, profile, toolchain, controller, hardware, threads, affinity,
                       overrides, boundary, declaration, implementation, contract, workload, capture, semantic_output):
            with self.subTest(context=mutate.__name__):
                changed = self.first(self.capture("b" * 40, change=mutate))["history"]
                self.assertEqual(changed["reason"], "")
                self.assertNotEqual(reference, changed["context"])

    def test_fixed_helper_executable_changes_split_even_with_identical_source_pins(self):
        def helper(digit):
            def change(snapshot, suite):
                executable = {"path": "/nix/store/" + digit + "-helper/bin/helper", "sha256": digit * 64}
                snapshot["provenance"]["nix_build"]["build"]["executables"]["helper"] = executable
                snapshot["tools"]["helper"] = {"kind": "executable", "tool_path": executable["path"], **executable}
                suite["tools"]["helper"] = {"kind": "executable", "version": "helper 1", **executable}
                for task in suite["tasks"]:
                    task["tool_ids"].append("helper")
                    task["argv"].append("{tool:helper}")
                for record in snapshot["records"]:
                    record["command"].append(executable["path"])
                    record["command_files_sha256"][executable["path"]] = executable["sha256"]
            return change
        a = self.first(self.capture(change=helper("7")))["history"]
        b = self.first(self.capture("b" * 40, change=helper("8")))["history"]
        self.assertEqual(a["reason"], b["reason"])
        self.assertEqual(a["reason"], "")
        self.assertNotEqual(a["context"], b["context"])
        self.assertEqual(a["context"]["fixed_executables"]["helper"]["sha256"], "7" * 64)
        self.assertNotIn("driver", a["context"]["fixed_executables"])

    def test_auxiliary_input_changes_split_including_receipt_like_filenames(self):
        def auxiliary(digit, name):
            def change(snapshot, suite):
                for task in suite["tasks"]:
                    task["inputs"][name] = name
                    task["workload_inputs"] = ["case"]
                for record in snapshot["records"]:
                    record["inputs_sha256"][name] = digit * 64
                    record["workload_inputs_sha256"] = {"case": record["inputs_sha256"]["case"]}
            return change
        for name in ("aux.json", "nix-build-receipt.json"):
            with self.subTest(input=name):
                a = self.first(self.capture(change=auxiliary("7", name)))["history"]
                b = self.first(self.capture("b" * 40, change=auxiliary("8", name)))["history"]
                self.assertEqual(a["reason"], b["reason"])
                self.assertEqual(a["reason"], "")
                self.assertNotEqual(a["context"], b["context"])
                self.assertEqual(a["context"]["runtime"][0]["input_hashes"][name], "7" * 64)
                self.assertEqual(a["context"]["runtime"][0]["receipt_inputs"], [])

    def test_only_byte_identified_nonworkload_receipts_follow_subject_revision(self):
        def metadata(snapshot, suite):
            paired = "variants" in snapshot["provenance"]["nix_build"]["build"]
            for task in suite["tasks"]:
                task["inputs"]["metadata.json"] = "metadata.json"
                task["workload_inputs"] = ["case"]
            for record in snapshot["records"]:
                digit = "7" if record["variant"] in ("parent", "old") else "8"
                digest = digit * 64
                if paired:
                    variant = snapshot["provenance"]["nix_build"]["build"]["variants"][record["variant"]]
                    variant["receipt_sha256"] = digest
                else:
                    digest = snapshot["provenance"]["nix_build_receipt_sha256"]
                record["inputs_sha256"]["metadata.json"] = digest
                record["workload_inputs_sha256"] = {"case": record["inputs_sha256"]["case"]}
        for paired in (False, True):
            with self.subTest(composed=paired):
                analysis = analyze(self.capture(change=metadata, paired=paired))
                values = [item["history"] for item in analysis["series"] if item["metric"] == "completion_ns"]
                self.assertTrue(all(value["reason"] == "" for value in values))
                self.assertTrue(all(value["context"]["runtime"][0]["receipt_inputs"] == ["metadata.json"] for value in values))
                self.assertTrue(all("metadata.json" not in value["context"]["runtime"][0]["input_hashes"] for value in values))
                if paired:
                    self.assertEqual(values[0]["context"], values[1]["context"])

    def test_missing_or_inconsistent_source_build_and_runtime_provenance_remains_unplotted(self):
        def archive(snap, suite):
            snap["provenance"]["nix_build"]["sources"]["engine"].update(kind="archive", revision="v1")
        def dirty(snap, suite):
            snap["provenance"]["nix_build"]["sources"]["engine"]["dirty"] = True
        def missing_subject(snap, suite):
            snap["provenance"]["nix_build"]["subjects"] = {}
        def missing_harness(snap, suite):
            snap["provenance"]["nix_build"]["comparison_context"].pop("adapter_sha256")
        def missing_environment(snap, suite):
            snap["records"][2].pop("environment")
        def varying_environment(snap, suite):
            snap["records"][3]["environment"]["RAYON_NUM_THREADS"] = "2"
        def changed_binary(snap, suite):
            snap["records"][2]["command_files_sha256"] = {snap["records"][2]["command"][0]: "9" * 64}
        def missing_executable(snap, suite):
            snap["records"][2]["command_files_sha256"] = {}
        def missing_witness(snap, suite):
            snap["validation"]["tasks"]["baseline-task"]["equivalence_fields"] = []
        def mismatched_subject(snap, suite):
            snap["provenance"]["nix_build"]["comparison_context"]["dependencies"]["engine"]["revision"] = "7" * 40
        for mutate in (archive, dirty, missing_subject, missing_harness, missing_environment,
                       varying_environment, changed_binary, missing_executable, missing_witness, mismatched_subject):
            with self.subTest(missing=mutate.__name__):
                history = self.first(self.capture(change=mutate))["history"]
                self.assertTrue(history["reason"])
                self.assertIn("unknown", history["context"])

    def test_old_controllers_do_not_join_independent_captures(self):
        def old(snapshot, suite):
            snapshot["provenance"].pop("controller_source_sha256")
        a = self.first(self.capture(change=old))["history"]["context"]
        b = self.first(self.capture("b" * 40, change=old))["history"]["context"]
        self.assertNotEqual(a, b)

    def test_missing_variant_mapping_and_archive_links_are_explicit(self):
        def broken(snapshot, suite):
            snapshot["provenance"]["nix_build"]["build"]["variants"]["parent"]["original_task_variants"] = {}
        history = self.first(self.capture(change=broken, paired=True))["history"]
        self.assertIn("unambiguous", history["reason"])
        self.assertIsNone(history["revision"])
        def archived(snapshot, suite):
            value = snapshot["provenance"]["nix_build"]["sources"]["engine"]
            value.update(kind="archive", revision="v1", url="https://example.org/source.tar.gz")
            value.pop("canonical_project_url")
        history = self.first(self.capture(change=archived))["history"]
        self.assertEqual(history["repository"], "")
        self.assertIsNone(history["revision"])


if __name__ == "__main__":
    unittest.main()
