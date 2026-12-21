"""Project Nix source and runtime evidence for conservative commit histories.

Only the explicitly mapped subject moves along the x axis. Its built binary and
store identities remain evidence, while declared harness inputs, other sources,
compiler settings and actual runtime controls define a history configuration.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit

from .schema import REVISION, SHA256
from .snapshot import sha256


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def controller_source_sha256() -> str:
    """Match the Nix framework inventory, including the actual imported runner."""
    inventory = [{"name": path.name, "sha256": sha256(path)}
                 for path in sorted(Path(__file__).parent.glob("*.py"))]
    return hashlib.sha256(_canonical(inventory).encode()).hexdigest()


def _selection(receipt: dict, task: dict):
    build = receipt.get("build", {})
    if not isinstance(build, dict):
        return None
    if "variants" not in build:
        context = receipt.get("comparison_context")
        if isinstance(context, dict) and context.get("assembly"):
            # An assembly without its variants map has no task-to-receipt mapping.
            return None
        return receipt, "", "", task["id"], task["variant"]
    variants = build["variants"]
    if not isinstance(variants, dict):
        return None
    matches = []
    for label, variant in variants.items():
        if not isinstance(variant, dict):
            continue
        originals = variant.get("original_task_variants", {})
        if not isinstance(originals, dict):
            continue
        for original, implementation in originals.items():
            package = variant.get("package_path", "")
            if (isinstance(implementation, str) and isinstance(package, str)
                    and task["id"] == label + "." + original):
                matches.append((variant.get("receipt"), label, package, original, implementation))
    if len(matches) != 1 or not isinstance(matches[0][0], dict):
        return None
    return matches[0]


def _source(source: dict, *, moving: bool = False) -> dict:
    # Do not strip arbitrary hashes: only the declared subject's source identity
    # can vary. Fixed dependency NAR/archive hashes and all unknown fields remain.
    omitted = {"store_path"}
    if moving:
        omitted |= {"revision", "nar_hash"}
    return {key: value for key, value in source.items() if key not in omitted}


def _repository(source: dict) -> str:
    url = source.get("canonical_project_url", source.get("url", ""))
    if not isinstance(url, str):
        return ""
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password or parsed.query or parsed.fragment:
        return ""
    # Source archive and flake locators are evidence, never commit-page roots.
    if source.get("kind") != "git":
        return ""
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path.removesuffix(".git").rstrip("/"), "", ""))


def _host(snapshot: dict) -> dict:
    host = copy.deepcopy(snapshot.get("host", {}))
    for key in ("loadavg", "load_average_start", "load_average_end"):
        host.pop(key, None)
    if isinstance(host.get("selected_cpu_info"), str):
        host["selected_cpu_info"] = "\n".join(line for line in host["selected_cpu_info"].split("\n")
            if not line.startswith(("cpu MHz", "bogomips")))
    return host


def _declaration(value, label: str, package: str):
    if isinstance(value, str):
        if label:
            for kind in ("tool", "source"):
                value = value.replace("{" + kind + ":" + label + ".", "{" + kind + ":")
            value = value.replace("{suite_dir}/variants/" + label, "{suite_dir}")
        if package:
            value = value.replace(package + "/", "{suite_dir}/")
            if value == package:
                value = "{suite_dir}"
        return value
    if isinstance(value, list):
        return [_declaration(item, label, package) for item in value]
    if isinstance(value, dict):
        return {key: _declaration(item, label, package) for key, item in value.items()}
    return value


# Characters that end one path within a larger value (search paths, `--flag=`
# options, lists). An unknown staging root is assumed not to contain them; a
# root recovered from this sample's own expanded templates may.
_DELIMITERS = ":=,; \t\n\"'"
_PLACEHOLDER = re.compile(r"\{((?:source|tool|input):[A-Za-z0-9_.-]+|[A-Za-z_][A-Za-z0-9_]*)\}")
# Every `{tool:...}` placeholder, including inside `--flag={tool:...}` values.
_TOOL = re.compile(r"\{tool:([^}]+)\}")
_SEGMENT = re.compile("[" + re.escape(_DELIMITERS) + "]")


def _declared_pairs(task: dict, record: dict) -> list[tuple[str, str]]:
    """(template, executed value) pairs of this record's command and explicit environment."""
    declared = (task.get("validation_command", task.get("argv")) if record.get("phase") == "validation"
                else task.get("argv"))
    executed = record.get("command")
    pairs = []
    if isinstance(declared, list) and isinstance(executed, list) and len(declared) == len(executed):
        pairs += zip(declared, executed)
    environment, values = task.get("environment"), record.get("environment")
    if isinstance(environment, dict) and isinstance(values, dict):
        pairs += [(template, values.get(key)) for key, template in environment.items()]
    return [(template, value) for template, value in pairs if isinstance(template, str) and isinstance(value, str)]


def _staging_roots(task: dict, record: dict, work: str) -> list[str]:
    """Exact staging roots this sample expanded into `{workdir}` or `{input:...}` templates."""
    roots = []
    for template, value in _declared_pairs(task, record):
        parts, named, last = [], False, 0
        for match in _PLACEHOLDER.finditer(template):
            parts.append(re.escape(template[last:match.start()]))
            key, last = match[1], match.end()
            if key == "workdir" or key.startswith("input:"):
                suffix = work if key == "workdir" else "/tasks/" + task["id"] + "/inputs/" + key[len("input:"):]
                parts.append(("(?P=root)" if named else "(?P<root>/.*?)") + re.escape(suffix))
                named = True
            else:
                parts.append(".*?")
        parts.append(re.escape(template[last:]))
        found = re.fullmatch("".join(parts), value, re.DOTALL) if named else None
        if found:
            roots.append(found["root"])
    # Command file digests are keyed by resolved paths.
    return list(dict.fromkeys(form for root in roots for form in (root, str(Path(root).resolve()))))


def _workdir_pattern(task: dict, record: dict) -> re.Pattern:
    """Match exactly this sample's absolute work directory, wherever it occurs."""
    work = f"/tasks/{task['id']}/{record['phase']}-{record['repeat']:04d}/work"
    boundary = "(?:^|(?<=[" + re.escape(_DELIMITERS) + "]))"
    end = "(?=/|$|[" + re.escape(_DELIMITERS) + "])"
    # The literal recovered roots, which may contain spaces or other
    # delimiters, are used exclusively once known: other roots naming the same
    # relative work directory stay untouched. Only when no root was recovered
    # does a generic root, stopping at any delimiter, stand in.
    roots = [re.escape(root) for root in sorted(_staging_roots(task, record, work), key=len, reverse=True)]
    if not roots:
        roots = ["/[^" + re.escape(_DELIMITERS) + "]*?"]
    return re.compile(boundary + "(?:" + "|".join(roots) + ")" + re.escape(work) + end)


def _suite_root(task: dict, record: dict) -> list[str]:
    """The captured suite directory, from a `{suite_dir}/...` argument the command expanded."""
    declared = task.get("validation_command", task["argv"]) if record.get("phase") == "validation" else task["argv"]
    executed = record.get("command")
    if not isinstance(declared, list) or not isinstance(executed, list) or len(declared) != len(executed):
        return []
    for template, value in zip(declared, executed):
        if (isinstance(template, str) and isinstance(value, str) and template.startswith("{suite_dir}/")
                and "{" not in template[len("{suite_dir}"):] and value.startswith("/")
                and value.endswith(template[len("{suite_dir}"):])):
            root = value[:len(value) - len(template) + len("{suite_dir}")]
            if root:
                # Command file digests are keyed by resolved paths.
                return list(dict.fromkeys((root, str(Path(root).resolve()))))
    return []


def _referenced_tools(task: dict, overrides: dict) -> list[str]:
    """Every tool this task uses: its declared ids, then others its templates name.

    The runner expands `{tool:...}` from the bindings of all selected tasks,
    so a template can name a tool that only another task declares. It applies
    the capture's environment overrides first, so a replaced declaration is
    never expanded.
    """
    environment = {**(task.get("environment") or {}), **overrides}
    templates = [task.get("argv"), task.get("validation_command"), environment]
    return list(dict.fromkeys([*task["tool_ids"], *_TOOL.findall(_canonical(templates))]))


def _bound_executable(executables: dict, bindings: dict, name: str, label: str) -> dict | None:
    """The receipt executable that a retained tool binding matches exactly, if any."""
    executable = executables.get(name.removeprefix(label + ".") if label else name, {})
    binding = bindings.get(name, {})
    if (not SHA256.fullmatch(str(executable.get("sha256", "")))
            or executable.get("path") not in (binding.get("path"), binding.get("tool_path"))
            or executable.get("sha256") != binding.get("sha256")):
        return None
    return executable


def _is_sha256(value) -> bool:
    return isinstance(value, str) and bool(SHA256.fullmatch(value))


def _same_content(executable: dict, found) -> bool:
    """Whether file evidence is an actual content hash equal to the receipt's."""
    return _is_sha256(found) and executable.get("sha256") == found


def _names_path(token: str, path: str) -> bool:
    """Whether an argument contains this exact path, not merely a longer filename's prefix.

    What precedes the path is irrelevant: short options attach it directly,
    as in `-r/nix/store/...`. `+` continues a filename, as in `clang++`.
    """
    return bool(re.search(re.escape(path) + r"(?![\w.+-])", token))


def _path_forms(path: str) -> tuple[str, ...]:
    """A path as named and as resolved, which is how command file digests are keyed."""
    try:
        return (path, str(Path(path).resolve())) if path.startswith("/") else (path,)
    except (OSError, ValueError):
        return (path,)


def _executable_failures(task: dict, record: dict, receipt_executables: dict, bound_tools: dict,
                         declares: bool, host: dict) -> list[str]:
    """Checks of this record's executed program and Nix-built executables.

    The program must have its actual content hash and, when the receipt
    declares executables, be one of them. A declared `{python}` program must
    instead be the interpreter the capture's host evidence records, by path
    and content. Every built executable the command names, by its expanded
    path or by a `{tool:...}` placeholder, whole or embedded in a larger
    argument such as `--reference=...` or `-r...`, must have its actual content
    hash, a valid SHA-256 that must match its receipt. `receipt_executables`
    covers every executable path the receipt declares, whether or not the
    capture selected a task that binds it. `bound_tools` covers all of the
    receipt's tool bindings, including those other tasks declare; a placeholder
    outside them fails when the receipt declares executables.
    """
    validation = record.get("phase") == "validation"
    phase = "validation" if validation else "measured"
    files, command = record["command_files_sha256"], record["command"]
    declared = task.get("validation_command", task["argv"]) if validation else task["argv"]
    declared = [token for token in declared if isinstance(token, str)] if isinstance(declared, list) else []
    runner_python = bool(declared) and declared[0] == "{python}"
    failures = []
    def digest(path):
        # A declared executable and its binding can name one file by two paths.
        executable = receipt_executables.get(path)
        aliases = [alias for alias, value in receipt_executables.items() if value is executable]
        return next((files[form] for form in (*_path_forms(path), *aliases) if form in files), None)
    if not _is_sha256(digest(command[0])):
        failures.append("The " + phase + " command lacks its actual executable content hash.")
    elif runner_python:
        if command[0] != host.get("python_executable") or digest(command[0]) != host.get("python_sha256"):
            failures.append("The " + phase + " program is not the Python interpreter its capture host records.")
    elif declares and not any(form in receipt_executables for form in _path_forms(command[0])):
        failures.append("The " + phase + " program is not an executable bound to its Nix receipt.")
    # Expanded executable paths anywhere in an argument, and whole or delimited
    # pieces that only resolve to one.
    pieces = [piece for token in command for piece in [token, *_SEGMENT.split(token)] if piece]
    required = {form for piece in pieces for form in _path_forms(piece) if form in receipt_executables}
    required |= {path for path in receipt_executables if any(_names_path(token, path) for token in command)}
    named = {match[1] for token in declared for match in _TOOL.finditer(token)}
    required |= {bound_tools[name] for name in named if name in bound_tools}
    if declares and not named <= bound_tools.keys():
        failures.append("The " + phase + " command names a tool that is not bound to its Nix receipt.")
    for path in sorted(required):
        found = digest(path)
        if found is None:
            failures.append("The " + phase + " command lacks the content hash of a Nix-built executable it names.")
        elif not _same_content(receipt_executables[path], found):
            failures.append(("Validation" if validation else "Measured")
                            + " command content differs from its Nix executable receipt.")
    return failures


def _runtime_value(value: str, task: dict, record: dict, bindings: dict, label: str, package: str,
                   suite_roots: list[str] | tuple[str, ...] = ()) -> str:
    # Resolve only retained bindings. Random staging roots are normalized only
    # when the complete value names this task's staged input directory, or at
    # path boundaries naming this sample's work directory.
    for name in task["inputs"]:
        suffix = "/tasks/" + task["id"] + "/inputs/" + name
        if value.startswith("/") and value.endswith(suffix) and name in record.get("inputs_sha256", {}):
            return "{input:" + name + "}"
    # The work directory and paths inside it (state directories, staged copies
    # of inputs) keep only their location relative to {workdir}, including
    # inside search paths and `--option=` values.
    value = _workdir_pattern(task, record).sub("{workdir}", value)
    for root in suite_roots:
        if value == root or value.startswith(root + "/"):
            value = "{suite_dir}" + value[len(root):]
            break
    for name in task["tool_ids"]:
        binding = bindings.get(name, {})
        original = name.removeprefix(label + ".") if label else name
        for field, kind in (("tool_path", "tool"), ("source_path", "source")):
            path = binding.get(field)
            if isinstance(path, str) and path:
                value = value.replace(path, "{" + kind + ":" + original + "}")
    return _declaration(value, label, package)


def project_history(snapshot: dict, task: dict, metric: str, definition: dict,
                    records: list[dict], workload: dict | None, qualification: dict) -> dict | None:
    """Add source/context metadata, without altering any measurement or statistic."""
    receipt = snapshot.get("provenance", {}).get("nix_build")
    if not isinstance(receipt, dict):
        return None
    build = receipt.get("build")
    comparison = receipt.get("comparison_context")
    # A packaged-variants assembly pairs revisions of one task. Retained even
    # when its mapping is missing, so that such pairs fail closed.
    packaged = bool(isinstance(build, dict) and "variants" in build
                    or isinstance(comparison, dict) and comparison.get("assembly"))
    result = {"schema_version": 1, "kind": "nix-build", "revision": None, "repository": "",
              "capture": "timing", "reason": "", "context": {}, "evidence": {"packaged_variants": packaged}}
    errors = []
    # Executables that ran with content differing from, or without content
    # evidence for, their Nix receipt. Built executables are excluded from the
    # fixed harness, so these failures gate packaged revision pairs directly.
    unverified = []
    if not all(key in task for key in ("id", "variant", "engine", "inputs", "tool_ids", "argv")):
        result["reason"] = "Nix capture lacks its retained task declaration."
        result["context"] = {"unknown": snapshot["id"] + ":" + str(task.get("task", "unknown"))}
        return result
    selected = _selection(receipt, task)
    if selected is None:
        result["reason"] = "Nix variant does not have an unambiguous retained task-to-receipt mapping."
        result["context"] = {"unknown": snapshot["id"] + ":" + task["id"]}
        return result
    outer_receipt = receipt
    receipt, label, package, original_task, implementation = selected
    # Tools that only a template names are used like the declared ones: they
    # are bound to the receipt, held fixed and normalized identically.
    overrides = snapshot.get("provenance", {}).get("explicit_environment")
    task = {**task, "tool_ids": _referenced_tools(task, overrides if isinstance(overrides, dict) else {})}
    receipt_digest = (outer_receipt["build"]["variants"][label].get("receipt_sha256") if label else
                      snapshot.get("provenance", {}).get("nix_build_receipt_sha256"))
    if not isinstance(receipt_digest, str) or not SHA256.fullmatch(receipt_digest):
        receipt_digest = None
    sources = receipt.get("sources", {})
    subjects = receipt.get("subjects", {})
    if not isinstance(sources, dict) or not isinstance(subjects, dict) or any(not isinstance(value, dict) for value in sources.values()):
        result["reason"] = "Nix receipt does not retain valid source and subject mappings."
        result["context"] = {"unknown": snapshot["id"] + ":" + task["id"]}
        return result
    subject = subjects.get(task["engine"])
    if not isinstance(subject, str):
        subject = None
    source = sources.get(subject, {})
    for value in sources.values():
        kind = value.get("kind")
        if (kind == "git" and not REVISION.fullmatch(str(value.get("revision", "")))
                or kind == "archive" and not SHA256.fullmatch(str(value.get("archive_sha256", "")))
                or kind not in ("git", "archive")):
            errors.append("Nix sources do not all retain immutable Git or archive identities.")
    if not source:
        errors.append("No Nix source subject is declared for the measured engine.")
    elif source.get("kind") != "git" or not REVISION.fullmatch(str(source.get("revision", ""))):
        errors.append("No complete Git commit for the Nix subject; archive/version evidence is retained.")
    else:
        result.update(revision=source["revision"], repository=_repository(source))
    if any(value.get("dirty", False) for value in sources.values() if isinstance(value, dict)):
        errors.append("Dirty Nix source evidence does not identify an immutable measured context.")
    context = copy.deepcopy(receipt.get("comparison_context", {}))
    build = receipt.get("build", {})
    if not isinstance(context, dict):
        context = {}
    if not isinstance(build, dict):
        build = {}
    harness = any(context.get(key) for key in ("adapter_sources", "adapter_sha256", "harness_sha256"))
    infrastructure = all(build.get(key) for key in ("system", "nixpkgs", "framework_sha256", "hyperfine"))
    compiler = build.get("toolchain") or context.get("toolchain") or context.get("python")
    profile = context.get("profile") or build.get("profile") or context.get("python")
    if not context or not harness or not infrastructure or not compiler or not profile:
        errors.append("Nix receipt lacks complete fixed harness, toolchain or build-profile context.")
    dependencies = context.get("dependencies", {})
    if isinstance(dependencies, dict) and subject in dependencies:
        dependency = dependencies[subject]
        if not isinstance(dependency, dict) or any(key in dependency and key in source and dependency[key] != source[key]
                for key in ("kind", "url", "revision", "nar_hash", "archive_sha256")):
            errors.append("Nix subject and declared dependency identities disagree.")
        else:
            dependencies[subject] = _source(dependency, moving=True)
    fixed_build = {key: value for key, value in build.items() if key not in ("adapter", "executables", "variants")}
    if isinstance(build.get("adapter"), dict):
        fixed_build["adapter"] = {key: value for key, value in build["adapter"].items()
                                  if key not in ("path", "derivation")}
    bindings = snapshot.get("tools", {})
    executables = build.get("executables", {})
    # A receipt that declares (or malformedly retains, including as an
    # explicit null) built executables binds every tool of its package:
    # sealed packages declare each one.
    declares = "executables" in build and executables != {}
    if not isinstance(executables, dict) or any(not isinstance(value, dict) for value in executables.values()):
        if declares:
            unverified.append("The Nix receipt's executable declaration is malformed.")
        executables = {}
    bound_executables = {}
    fixed_executables = {}
    adapter_path = build.get("adapter", {}).get("path", "") if isinstance(build.get("adapter"), dict) else ""
    for name in task["tool_ids"]:
        original = name.removeprefix(label + ".") if label else name
        executable, binding = _bound_executable(executables, bindings, name, label), bindings.get(name, {})
        if executable is None:
            # A tool the receipt does not declare keeps its actual content in
            # the fixed harness below. A receipt that declares executables,
            # however, binds this tool: a repinned or undeclared binding is
            # excluded from that harness, so it fails verification.
            errors.append("Measured executable bindings do not match the retained Nix receipt.")
            if declares:
                unverified.append("A task executable binding does not match its Nix receipt executable.")
        elif binding.get("tool_path"):
            bound_executables[binding["tool_path"]] = executable
            path = executable["path"]
            # Only this explicitly declared compiled adapter output may move
            # with the subject. Independent helper executables stay fixed.
            moving = isinstance(adapter_path, str) and adapter_path and (path == adapter_path or path.startswith(adapter_path + "/"))
            if not moving:
                fixed_executables[original] = {**executable, "resolved_path": binding["tool_path"]}
    # Commands are verified against every executable this receipt declares and
    # every binding of it, not only those of this task: a command can name one
    # that another task supplies, or literally one that no selected task binds.
    receipt_tools = {}
    receipt_executables = {form: executable for executable in executables.values()
                           if isinstance(executable.get("path"), str) and executable["path"].startswith("/")
                           for form in _path_forms(executable["path"])}
    for name, binding in bindings.items():
        executable = _bound_executable(executables, bindings, name, label) \
            if not label or name.startswith(label + ".") else None
        if executable is not None and binding.get("tool_path"):
            receipt_tools[name] = binding["tool_path"]
            receipt_executables[binding["tool_path"]] = executable
    capture_host = snapshot.get("host", {})
    runtime = []
    measured = [record for record in records if record.get("phase") == "measure"]
    for record in measured:
        command = record.get("command")
        executed = (isinstance(command, list) and bool(command) and all(isinstance(value, str) for value in command)
                    and isinstance(record.get("command_files_sha256"), dict))
        if not executed:
            # A measurement without its executed command or file content
            # evidence still contributes samples, so it fails verification
            # rather than being skipped by it.
            unverified.append("A measured command lacks its executed command or file content evidence.")
        else:
            # Every sample that ran is verified, before any other missing
            # metadata excludes it from the runtime context.
            unverified += _executable_failures(task, record, receipt_executables, receipt_tools, declares, capture_host)
            unverified += ["Measured command content differs from its Nix executable receipt."
                           for path, digest in record["command_files_sha256"].items()
                           if path in receipt_executables and not _same_content(receipt_executables[path], digest)]
        if (not executed or not all(key in record for key in ("environment", "cpu", "measurement_backend"))
                or not isinstance(record.get("environment"), dict)
                or any(not isinstance(value, str) for value in record.get("environment", {}).values())):
            errors.append("Task-specific runtime environment, affinity, backend or executable evidence is missing.")
            continue
        # Timed `{suite_dir}/...` scripts are named relative to their package.
        roots = _suite_root(task, record)
        normalize = lambda value: _runtime_value(value, task, record, bindings, label, package, roots)
        inputs = record.get("inputs_sha256", {})
        if (not isinstance(inputs, dict) or not set(task["inputs"]) <= inputs.keys()
                or any(not SHA256.fullmatch(str(value)) for value in inputs.values())):
            errors.append("Declared input content hashes are missing or invalid.")
            inputs = {}
        workload_names = task.get("workload_inputs", list(task["inputs"]))
        # A metadata receipt is the sole input allowed to follow the subject.
        # Its retained byte digest identifies it, regardless of its filename.
        receipt_inputs = sorted(name for name, digest in inputs.items()
                                if name not in workload_names and receipt_digest is not None and digest == receipt_digest)
        fixed_inputs = {name: digest for name, digest in inputs.items() if name not in receipt_inputs}
        files = {normalize(path): digest for path, digest in record["command_files_sha256"].items()
                 if path not in bound_executables}
        runtime.append({"environment": {key: normalize(value) for key, value in record["environment"].items()},
                        "cpu": record["cpu"], "backend": record["measurement_backend"],
                        "command": [normalize(value) for value in record["command"]],
                        "command_files": files, "input_hashes": fixed_inputs, "receipt_inputs": receipt_inputs,
                        "stdin": record.get("stdin"),
                        "timeout_seconds": record.get("timeout_seconds")})
    contexts = {_canonical(value): value for value in runtime}
    if len(contexts) != 1:
        errors.append("Measurement runtime settings are missing or differ within this capture.")
    # The validator that actually ran, not only the receipt's declared digest:
    # its normalized command and the content of every non-built file it named.
    validation = []
    for record in records:
        if record.get("phase") != "validation":
            continue
        command = record.get("command")
        executed = (isinstance(command, list) and bool(command) and all(isinstance(value, str) for value in command)
                    and isinstance(record.get("command_files_sha256"), dict))
        if not executed:
            unverified.append("A validation command lacks its executed command or file content evidence.")
        else:
            unverified += _executable_failures(task, record, receipt_executables, receipt_tools, declares, capture_host)
            unverified += ["Validation command content differs from its Nix executable receipt."
                           for path, digest in record["command_files_sha256"].items()
                           if path in receipt_executables and not _same_content(receipt_executables[path], digest)]
        if (not executed or not isinstance(record.get("environment"), dict)
                or any(not isinstance(value, str) for value in record["environment"].values())):
            errors.append("Executed validation command, environment or file content evidence is missing.")
            continue
        roots = _suite_root(task, record)
        normalize = lambda value: _runtime_value(value, task, record, bindings, label, package, roots)
        files = {normalize(path): digest for path, digest in record["command_files_sha256"].items()
                 if path not in bound_executables}
        validation.append({"command": [normalize(value) for value in record["command"]], "command_files": files,
                           "environment": {key: normalize(value) for key, value in record["environment"].items()}})
    if "validation_command" in task and not validation:
        errors.append("The declared validation command has no executed validation record.")
    unverified = list(dict.fromkeys(unverified))
    errors += unverified
    if workload is None:
        errors.append("Immutable workload input identity is missing or inconsistent.")
    if not qualification.get("fields") or qualification.get("value") is None:
        errors.append("An exact accepted semantic witness is missing from the retained validation evidence.")
    host = _host(snapshot)
    if not any(key in host for key in ("selected_cpu_info", "uname", "hostname", "platform", "machine", "cpu", "cpu_count")):
        errors.append("Stable hardware identity is missing from the capture.")
    provenance = snapshot.get("provenance", {})
    controller = provenance.get("controller_source_sha256")
    if not isinstance(controller, str) or not SHA256.fullmatch(controller):
        # Old receipts can still join the variants of one actual controller run.
        # Independent captures without its source identity remain separate.
        controller = {"unknown_controller_snapshot": snapshot["id"]}
    declaration = {key: task[key] for key in ("argv", "validation_command", "environment", "expected",
                   "equivalence_fields", "validation_equivalence_fields", "timeout_seconds") if key in task}
    capture = context.get("capture_mode", "timing")
    result["capture"] = capture if isinstance(capture, str) and capture else "unspecified"
    result["context"] = {"subject": subject, "project": _source(source, moving=True),
        "fixed_sources": {name: _source(value) for name, value in sources.items() if name != subject},
        "build": fixed_build, "fixed_executables": fixed_executables,
        "comparison_context": context, "controller": controller,
        "suite": snapshot["suite_id"], "task": original_task, "implementation": implementation,
        "declaration": _declaration(declaration, label, package),
        "explicit_environment": _declaration(provenance.get("explicit_environment", {}), label, package),
        "runtime": list(contexts.values()),
        "validation": list({_canonical(value): value for value in validation}.values()),
        "host": host, "workload": workload,
        "metric": {"id": metric, **definition}, "qualification": qualification,
        "contract": snapshot.get("contracts", {}).get(task["contract"]),
        "clock": {key: provenance.get(key) for key in ("clock", "measurement_backend", "process_wall_includes",
                   "process_wall_source", "hyperfine_environment")}}
    result["evidence"] = {"packaged_variants": packaged, "receipt": provenance.get("nix_build_receipt"),
        "receipt_sha256": provenance.get("nix_build_receipt_sha256"), "variant": label,
        "original_task": original_task, "original_variant": implementation,
        "executable_verification": unverified,
        "subject": subject, "source": copy.deepcopy(source), "executables": copy.deepcopy(executables),
        "runtime_records": [{key: record.get(key) for key in ("phase", "repeat", "command", "environment", "cpu",
                             "measurement_backend", "command_files_sha256", "inputs_sha256", "workload_inputs_sha256")} for record in measured]}
    result["reason"] = " ".join(dict.fromkeys(errors))
    if errors:
        result["context"]["unknown"] = snapshot["id"] + ":" + task["id"]
    return result


# Everything that must stay fixed when only the mapped subject source moves:
# the retained harness hashes, other sources, build settings, fixed helper
# executables, the normalized task declaration (timed argv, validation
# command, environment, witnesses and timeout), the original implementation
# variant, the validator files that actually ran and the files the timed
# command actually named (other than its Nix-built tool executables).
HARNESS_FIELDS = ("subject", "project", "fixed_sources", "build", "fixed_executables",
                  "comparison_context", "implementation", "declaration", "explicit_environment",
                  "contract", "validation")


def _harness(history) -> tuple[tuple, dict] | None:
    if not isinstance(history, dict) or history.get("kind") != "nix-build":
        return None
    context, evidence = history.get("context", {}), history.get("evidence", {})
    if not isinstance(context, dict) or not isinstance(evidence, dict) or not evidence.get("original_task"):
        return None
    # One original task id is one role. Its implementation variant is part of
    # the fixed harness, so renaming it cannot opt a revision pair out of it.
    role = (context.get("suite"), evidence.get("original_task"))
    runtime = [value for value in context.get("runtime", []) if isinstance(value, dict)] \
        if isinstance(context.get("runtime"), list) else []
    inputs = sorted({_canonical({key: value.get(key) for key in ("input_hashes", "receipt_inputs")})
                     for value in runtime})
    files = sorted({_canonical(value.get("command_files")) for value in runtime})
    return role, {**{field: context.get(field) for field in HARNESS_FIELDS}, "inputs": inputs,
                  "command_files": files}


def _packaged(history) -> bool:
    return (isinstance(history, dict) and history.get("kind") == "nix-build"
            and isinstance(history.get("evidence"), dict) and history["evidence"].get("packaged_variants") is True)


def _unverified(history) -> list:
    """The executable checks against its Nix receipt that this history failed."""
    evidence = history.get("evidence") if isinstance(history, dict) else None
    failures = evidence.get("executable_verification") if isinstance(evidence, dict) else None
    return failures if isinstance(failures, list) else []


def revision_pair_reason(left, right) -> str | None:
    """Reject a revision pair of one original task whose fixed harness differs.

    Different tasks of one capture (other engines or implementation variants,
    each with its own original task id) legitimately declare different
    commands and are left to the semantic gates. A series of a packaged-variants
    assembly without its retained task-to-receipt mapping or history context,
    however, cannot be placed in any role and fails closed. So does a pair
    involving such a series when either side's measured or validating
    executables failed verification against their Nix receipts: built
    executables are checked there, not in the fixed harness.
    """
    a, b = _harness(left), _harness(right)
    unmapped = [(side, history) for side, history, harness in (("baseline", left, a), ("candidate", right, b))
                if _packaged(history) and harness is None]
    if unmapped:
        return ("Packaged variant lacks its retained task-to-receipt mapping or history context, so its fixed "
                "harness cannot be verified (" + "; ".join(
                    side + ": " + str(history.get("reason") or "no original task") for side, history in unmapped) + ").")
    unverified = [(side, failures) for side, history in (("baseline", left), ("candidate", right))
                  for failures in [_unverified(history)] if failures]
    if unverified and (_packaged(left) or _packaged(right)):
        return ("Packaged variant executables fail verification against their Nix receipts (" + "; ".join(
            side + ": " + " ".join(map(str, failures)) for side, failures in unverified) + ").")
    if a is None or b is None or a[0] != b[0]:
        return None
    if _canonical(a[1]) != _canonical(b[1]):
        differing = sorted(key for key in a[1] if _canonical(a[1][key]) != _canonical(b[1][key]))
        return ("Fixed harness, task declaration or build context differs between revisions of one task: "
                + ", ".join(differing) + ".")
    return None
