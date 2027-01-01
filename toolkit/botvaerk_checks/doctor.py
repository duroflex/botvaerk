"""doctor: check a project against its own manifest. No fixed list of project parts lives here."""
import argparse
import dataclasses
import datetime
import fnmatch
import os
import re
import sys

import botvaerk_migrate
from botvaerk_forge import ci
from . import inventory as inv
from . import manifest as mf
from . import parts as parts_pkg
from . import pin_age
from . import report, roles, runner
from . import strict_json
from .lib import protected
from .lib.codeowners import LOCATIONS
from .lib import rules as rl
from .parts import check_module
from .api import Result, Status
from .config import ConfigError
from .root import CHECK_DIR, FsRoot, SplitRoot

INVENTORY = inv.DEFAULT_PATH


DOCTOR_OWNER = "architect"  # doctor judges the project's declared rules; role from roles.py
INVENTORY_KEY = "inventory:coverage"
TOKEN_NOTE = "checked in the separate status-check run, which has the token and executes no project code"


def _result(rid, findings=(), evidence="", skip=False):
    status = Status.SKIP if skip else (Status.FAIL if findings else Status.PASS)
    return Result(rid, status, tuple(findings), evidence)


def check_stages(m):
    missing = [s for s in mf.STAGES if s not in m["stages"]]
    findings = [f"Stage '{s}' is not declared; add it to stages with used true, or used false and a reason." for s in missing]
    return _result("doctor.stages", findings, ", ".join(f"{s}={'used' if v['used'] else 'not used'}" for s, v in m["stages"].items()))


def check_part(part, kinds, root, mode="all"):
    kind = part["kind"]
    mod = kinds.get(kind)
    ident = next((str(part[f]) for f in (mod.FIELDS if mod else ()) if f in part), "?")
    rid = f"part.{kind}:{ident}"
    if mod is None:
        return _result(rid, [f"Unknown part kind '{kind}'; this toolkit knows: {', '.join(sorted(kinds))}. "
                             "Fix the spelling, or update the toolkit if the kind is newer."])
    bad = [f for f in mod.FIELDS if not isinstance(part.get(f), str) or not part[f].strip()]
    extra = sorted(set(part) - set(mod.FIELDS) - {"kind"})
    if bad or extra:
        return _result(rid, [f"Part of kind '{kind}' needs text fields {', '.join(mod.FIELDS)}"
                             + (f"; missing or empty: {', '.join(bad)}" if bad else "")
                             + (f"; unknown: {', '.join(extra)}" if extra else "") + "."])
    if mode == "skip-token" and getattr(mod, "NEEDS_TOKEN", False):
        return _result(rid, [TOKEN_NOTE], ident, skip=True)
    try:
        return _result(rid, mod.validate(part, root), ident)
    except parts_pkg.Skip as s:
        return _result(rid, [str(s)], ident, skip=True)


def check_groups(parts, kinds, root):
    out = []
    for kind, mod in sorted(kinds.items()):
        group = [p for p in parts if p["kind"] == kind]
        if group and hasattr(mod, "validate_group"):
            out.append(_result(f"part.{kind}:all", mod.validate_group(group, root), f"{len(group)} parts"))
    return out


def check_not_used(m):
    return [_result(f"not-used.{k}", (), f"accepted: {why}") for k, why in sorted((m.get("not_used") or {}).items())]


def check_inventory(m, root, known_ids, path):
    try:
        steps = inv.load(path)
    except (OSError, inv.InventoryError) as e:
        why = str((m.get("not_used") or {}).get(INVENTORY_KEY, "")).strip()
        if why:
            return _result("doctor.inventory", [f"step coverage not checked, declared not_used '{INVENTORY_KEY}': {why}"], skip=True)
        return _result("doctor.inventory", [f"inventory missing or unreadable ({e}), so step coverage cannot be checked; "
                                            f"use a complete toolkit, or declare not_used '{INVENTORY_KEY}' with a reason"])
    used = {s for s, v in m["stages"].items() if v["used"]}
    if INVENTORY_KEY in (m.get("not_used") or {}):
        return _result("doctor.inventory", [f"stale not_used {INVENTORY_KEY}: the toolkit now ships an inventory; remove the line"],
                       f"{len(steps)} steps in the inventory")
    findings, planned = [], 0
    for s in steps:
        if s.get("kind") != "D" or (s.get("stage") != "any" and s.get("stage") not in used):
            continue
        if s.get("planned"):  # the toolkit has not shipped this check yet; nothing a project can register
            planned += 1
            continue
        cid = s.get("check")
        if cid in known_ids or (cid and root.config.waiver(cid)) or root.config.waiver(s["id"]):
            continue
        findings.append(f"Step '{s['id']}' ({s['stage']}) has no registered check"
                        + (f" '{cid}'" if cid else "") + "; add the check or an owner waiver in .botvaerk/config.json.")
    return _result("doctor.inventory", findings, f"{len(steps)} steps ({planned} planned, not required), stages in use: {', '.join(sorted(used))}")


def check_role_liveness(root, known_ids, today=None):
    """Per-role liveness: lists the declared rules (.botvaerk/rules.json, read from the trusted side) that are not alive, grouped by role.
    Run links are checked by syntax only here (doctor holds no token for runs); any.rules-alive verifies them against GitHub."""
    text = root.read_code(rl.PATH)
    if text is None:
        return _result("doctor.role-liveness", [f"no {rl.PATH} at the trusted root; rule liveness not checked"], skip=True)
    try:
        rules = rl.parse(text)
        default_age = rl.check_default_max_age(root.config.params("any.rules-alive").get("default_max_age_days"))
    except rl.RulesError as e:
        return _result("doctor.role-liveness", [str(e)])
    builtin = {c.id: c for c in runner.discover(project_dir=None)}
    ids = {i: builtin.get(i) for i in known_ids}
    workflows = {p: root.read_code(p) or "" for p in root.list_code(".github/workflows/") if p.endswith((".yml", ".yaml"))}
    flagged = rl.by_role(rules, check_exists=lambda c: c in ids, check_wired=lambda c: rl.wired_workflows(c, ids.get(c), workflows, getattr(root, "repo", None)),
                         workflow_problem=lambda p: rl.workflow_problem(p, root.read_code),
                         today=today or rl.utc_today(), default_max_age=default_age,
                         adr_exists=lambda p: root.read_code(p) is not None)  # the trusted side only
    findings = [f"[{role}] {sentence}" for role in sorted(flagged) for _, _, sentence in flagged[role]]
    result = _result("doctor.role-liveness", findings, "; ".join(roles.liveness(flagged)))
    if findings and not rl.blocking(flagged):
        return dataclasses.replace(result, status=Status.WARN)
    return result


GATE_TRIGGERS = frozenset({"pull_request", "pull_request_target", "merge_group"})


def _engine_runs(tree):
    """(event, check ids or None for all of the event) for each engine run in one workflow: a `botvaerk_checks run` line of a
    step, or a job calling the toolkit-pr reusable workflow. Deliberately looser than rl.wired_workflows: `if:`, `-P` and the
    trusted root decide whether a run is proof (doctor.role-liveness), not whether the job exists."""
    jobs = tree.get("jobs")
    for job in jobs.values() if isinstance(jobs, dict) else ():
        if not isinstance(job, dict):
            continue
        if "reusable-toolkit-pr.yml" in str(job.get("uses", "")):
            with_ = job.get("with")
            yield str(with_.get("event", "pr")) if isinstance(with_, dict) else "pr", None
        steps = job.get("steps")
        for step in steps if isinstance(steps, list) else ():
            run = str(step.get("run", "")) if isinstance(step, dict) else ""
            for line in run.replace("\\\n", " ").split("\n"):
                _, found, args = line.partition("botvaerk_checks run ")
                if not found or line.lstrip().startswith("#"):
                    continue
                # `*`: an unresolvable value such as "$VAR" reads as "", so `--only` then names no check instead of all of them
                opts = dict(re.findall(r"(--event|--only)[ =]+[\"']?([\w.,-]*)", args))
                if "--event" in opts:
                    yield opts["--event"], set(opts["--only"].split(",")) if "--only" in opts else None


def check_role_coverage(root, known_ids):
    """Every role of roles.py has a scheduled job (a weekly check or a workflow on `schedule`) and a gate (a PR or stage-move
    check, or a workflow on a PR trigger). Derived from what already exists: check owners and events, the workflows that run
    them and rules.json. WARN only, and SKIP without rules.json, so a project that only installs the toolkit never fails on it."""
    rid = "doctor.role-coverage"
    text = root.read_code(rl.PATH)
    if text is None:
        return _result(rid, [f"no {rl.PATH} at the trusted root; role coverage not checked"], skip=True)
    try:
        rules = rl.parse(text)
    except rl.RulesError:
        return _result(rid, [f"{rl.PATH} is unreadable (see doctor.role-liveness); role coverage not checked"], skip=True)
    builtin = {c.id: c for c in runner.discover(project_dir=None)}
    triggers, runs = {}, []  # runs: (event, check ids or None) that a trigger of its workflow can start
    for path in root.list_code(".github/workflows/"):
        if not path.endswith((".yml", ".yaml")):
            continue
        try:
            tree = rl.load_workflow(root.read_code(path) or "")
        except (RecursionError, IndexError, ValueError):
            continue  # unreadable: counts for nothing, as in any.rules-alive
        if not isinstance(tree, dict):
            continue
        triggers[path] = on = rl._triggers(tree.get("on"))
        runs += [(e, ids) for e, ids in _engine_runs(tree) if ("schedule" in on if e == "weekly" else rl._trigger_ok(e, on))]

    def ran(check_id, *events):
        check = builtin.get(check_id)
        return any(e in events and (check is None or e in check.events) and (check_id in ids if ids else check is not None)
                   for e, ids in runs)

    checks = {(c.owner, c.id) for c in builtin.values()}
    scheduled, gated = set(), set()
    for rule in rules:
        for kind, name in rl.enforcers(rule):
            if kind == "check" and name in known_ids:
                checks.add((rule["role"], name))
            elif kind == "workflow":
                if "schedule" in triggers.get(name, ()):
                    scheduled.add(rule["role"])
                if GATE_TRIGGERS & triggers.get(name, set()):
                    gated.add(rule["role"])
    scheduled |= {role for role, check_id in checks if ran(check_id, "weekly")}
    gated |= {role for role, check_id in checks if ran(check_id, "pr", "stage-move")}
    findings = []
    for role, _ in roles.ROLES:
        missing = ([] if role in scheduled else ["scheduled job"]) + ([] if role in gated else ["gate"])
        if missing:
            findings.append(f"[{role}] no {' and no '.join(missing)}; wire one of its checks into a workflow, or add a rule "
                            f"for the role to {rl.PATH} with enforced_by a workflow that runs on schedule or on a pull request.")
    result = _result(rid, findings, f"{len(scheduled)}/{len(roles.ROLES)} roles scheduled, {len(gated)}/{len(roles.ROLES)} gated")
    return dataclasses.replace(result, status=Status.WARN) if findings else result


_INPUT_RE = re.compile(r"^( *)protected_paths:[ \t]*(.*)$")


def _workflow_protected_inputs(text):
    """Entries of every `protected_paths:` caller input in one workflow text (block scalar or one-line value). An expression
    cannot be read; the input declaration of a reusable workflow has no value and gives nothing."""
    lines, out = text.splitlines(), []
    for i, line in enumerate(lines):
        m = _INPUT_RE.match(line)
        if not m:
            continue
        value = m.group(2).split(" #")[0].strip()
        if value[:1] in ("|", ">"):
            block = []
            for nxt in lines[i + 1:]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip(" ")) <= len(m.group(1)):
                    break
                if not nxt.strip().startswith("#"):
                    block.append(nxt)
            value = ",".join(block)
        if "${{" in value:
            continue
        out += [e.strip().strip("\"'").lstrip("/") for e in value.split(",") if e.strip().strip("\"'").lstrip("/")]
    return out


def _overrides(config):
    """[(where, globs)]: the lists in config.json that replace the protected paths for one check."""
    params = config.get("params") if isinstance(config.get("params"), dict) else {}
    out = []
    for check in ("build.protected-path-pure", "build.ready-means-ready"):
        value = (params.get(check) or {}).get("protected_paths")
        if value and isinstance(value, list):
            out.append((f"{check}.protected_paths", value))
    for i, rule in enumerate((params.get("build.base-allowed") or {}).get("allowed_bases") or []):
        for base, globs in (rule.get("base_paths") or {}).items() if isinstance(rule, dict) else ():
            if isinstance(globs, list) and any(fnmatch.fnmatchcase(b, base) for b in ("main", "master")):
                out.append((f"build.base-allowed rule #{i + 1} base_paths.{base}", globs))
    return out


def check_protected_paths(root):
    """One source for protected paths (#152). Reads the PROPOSED files (data root) as data, so drift shows before the merge and
    the PR that repairs it can pass. FAIL: an override list misses a top-level `protected_paths` entry. WARN: it misses a
    built-in (with top-level set) or a deprecated workflow input, or an input entry is not in the top-level list. None when the
    project has neither the key nor the input."""
    data = getattr(root, "data", root)
    text = data.read(protected.CONFIG_PATH)
    try:
        listed = protected.from_config_text(text)
        config = strict_json.loads(text) if text is not None else {}
    except ValueError as e:
        return _result("doctor.protected-paths", [str(e)])
    inputs = []
    for path in data.list_code(".github/workflows/"):
        if path.endswith((".yml", ".yaml")):
            inputs += _workflow_protected_inputs(data.read(path) or "")
    inputs = list(dict.fromkeys(inputs))
    if not listed and not inputs:
        return None
    fails, warns = [], []
    for where, globs in _overrides(config):
        globs = [str(g).lstrip("/") for g in globs]
        missing = [e for e in listed if not protected.covered(e, globs)]
        if missing:
            fails.append(f"{where} does not cover protected_paths {', '.join(missing)}: add them or remove the override.")
        builtin = [e for e in protected.BUILTIN_GLOBS if listed and not protected.covered(e, globs)]
        extra = [e for e in inputs if e not in listed and not protected.covered(e, globs)]
        if builtin or extra:
            warns.append(f"{where} does not cover {', '.join(builtin + extra)}, which the merge bot refuses.")
    stray = [e for e in inputs if e not in listed]
    if stray:
        warns.append(f"Workflow input protected_paths is deprecated; move {', '.join(stray)} to the top-level "
                     "protected_paths of .botvaerk/config.json (the checks do not read the input).")
    result = _result("doctor.protected-paths", fails or warns, f"{len(listed)} listed, {len(inputs)} from workflow inputs")
    return dataclasses.replace(result, status=Status.WARN) if warns and not fails else result


def check_old_names(root):
    """WARN when the project still uses a name of before 1.0 (the table in renames.json). Reads the data root as data.
    None when there is none, and for Botvaerk itself, which keeps the old names it still reads."""
    directory = getattr(getattr(root, "data", root), "dir", None)
    if directory is None or os.path.exists(os.path.join(directory, "toolkit", "renames.json")):
        return None
    changes, hand = botvaerk_migrate.plan(directory, use_git=False)
    simple = botvaerk_migrate.load_table()["migration"]["simple"]["what"]
    where = sorted(changes) + [i["where"] for i in hand if i["what"] == simple]
    if not where:
        return None
    finding = (f"Names from before 1.0 in {', '.join(where[:5])}{' and more' if len(where) > 5 else ''}. Run "
               "`PYTHONPATH=<botvaerk>/toolkit python3 -P -m botvaerk_migrate . --to <release commit>` (a dry run; --write changes the files).")
    return dataclasses.replace(_result("doctor.old-names", [finding]), status=Status.WARN)


def _unique(results):
    """Report ids must be unique; a repeat gets '#2', '#3', ... appended."""
    seen, out = {}, []
    for r in results:
        seen[r.check_id] = seen.get(r.check_id, 0) + 1
        out.append(r if seen[r.check_id] == 1 else dataclasses.replace(r, check_id=f"{r.check_id}#{seen[r.check_id]}"))
    return out


def check_pin_age(root, mode):
    """Only in a run that may use the API: a repo is named (--repo) and this is not the tokenless step."""
    if mode == "skip-token" or not getattr(root, "repo", None):
        return []
    return [r for r in (pin_age.check(root),) if r]


def diagnose(root, manifest_text, known_ids=(), inventory=None, mode="all", today=None):
    """Return the list of Results. Raises ManifestError for an unreadable or invalid manifest.
    mode: "all"; "skip-token" (parts needing the token report SKIP, nothing reads the repo API);
    "token-only" (only those parts run, so no project code is executed)."""
    m = mf.loads(manifest_text)
    inventory = inventory or INVENTORY
    kinds = parts_pkg.registry()
    if mode == "token-only":
        kinds = {k: v for k, v in kinds.items() if getattr(v, "NEEDS_TOKEN", False)}
        m = {**m, "parts": [p for p in m["parts"] if p["kind"] in kinds]}
        return _unique([check_part(p, kinds, root) for p in m["parts"]] + check_groups(m["parts"], kinds, root)
                       + check_pin_age(root, mode))
    results = [_result("doctor.config", (), f"owner {root.config.owner or '(none)'}"), check_stages(m)]
    if root.config.owner and root.config.owner != m["owner"]:
        results[0] = _result("doctor.config", [f"Owner '{m['owner']}' in the manifest differs from '{root.config.owner}' in config.json; make them equal."])
    results += [check_part(p, kinds, root, mode) for p in m["parts"]]
    results += check_groups(m["parts"], kinds, root)
    results += check_not_used(m)
    ids = set(known_ids)
    for p in m["parts"]:  # ids come from the sandboxed child; project code is never imported in this process
        if p["kind"] == check_module.KIND and isinstance(p.get("path"), str):
            ids.update(check_module.check_ids(p["path"], root))
    results.append(check_inventory(m, root, ids, inventory))
    results.append(check_role_liveness(root, ids, today))
    results.append(check_role_coverage(root, ids))
    results += [r for r in (check_protected_paths(root), check_old_names(root)) if r]
    results += check_pin_age(root, mode)
    return _unique(results)


RULE_FILES = (".botvaerk/manifest.json", ".botvaerk/config.json", ".botvaerk/profile.md", ".botvaerk/rules.json", *LOCATIONS)
RULE_DIRS = (CHECK_DIR, ".github/workflows")
BOOTSTRAP_NOTE = "no manifest at base: bootstrapping, the manifest applies after the owner merges"


def _rule_bytes(base, rel):
    full = os.path.realpath(os.path.join(base, rel))
    real = os.path.realpath(base)
    if not (full.startswith(real + os.sep) and os.path.isfile(full)):
        return None
    with open(full, "rb") as f:
        return f.read()


def _rule_paths(base):
    out = set(RULE_FILES)
    for d in RULE_DIRS:
        for dirpath, dirs, files in os.walk(os.path.join(base, d)):
            dirs[:] = [x for x in dirs if x != "__pycache__"]
            out.update(os.path.relpath(os.path.join(dirpath, f), base).replace(os.sep, "/") for f in files)
    return out


def rule_change_notice(trusted_dir, data_dir):
    """PASS row that lists rule files the PR changes. Those are judged by the trusted (old) rules, never by themselves."""
    changed = []
    for rel in sorted(_rule_paths(trusted_dir) | _rule_paths(data_dir)):
        a, b = _rule_bytes(trusted_dir, rel), _rule_bytes(data_dir, rel)
        if a != b:
            changed.append(f"{rel} ({'added' if a is None else 'removed' if b is None else 'changed'})")
    if not changed:
        return Result("rule-change-notice", Status.PASS, (), "no rule file differs between the trusted root and the PR")
    return Result("rule-change-notice", Status.PASS, (),
                  "this PR changes rule files, judged by the old rules; the new ones apply after the owner merges: " + ", ".join(changed))


def main(argv):
    p = argparse.ArgumentParser(prog="botvaerk_checks doctor")
    p.add_argument("--root", help="shorthand for --trusted-root and --data-root (local use)")
    p.add_argument("--trusted-root", help="rules and project check code are read only from here (the base commit)")
    p.add_argument("--data-root", help="files that parts declare are read from here (the PR head); never executed")
    p.add_argument("--event", choices=["pr", "local", "dispatch"], default="local")
    p.add_argument("--manifest")
    p.add_argument("--repo")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--migrate", action="store_true")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--skip-status-checks", action="store_true", help="skip parts that need a token (run this where project code executes, without a token)")
    g.add_argument("--only-status-checks", action="store_true", help="run only parts that need a token; executes no project code")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if a.migrate:
        print("error: no migration exists; only manifest schema botvaerk-manifest/1 exists, so there is nothing to migrate from or to. To move a project from 0.14.0 run `python3 -m botvaerk_migrate`.", file=sys.stderr)
        return 2
    pr = a.event == "pr"
    if pr and not (a.trusted_root and a.data_root):
        print("error: --event pr needs --trusted-root (the base commit) and --data-root (the PR head); "
              "--root is not accepted here and there is no fallback to the current directory.", file=sys.stderr)
        return 2
    if pr and a.manifest:
        print("error: --manifest is not accepted with --event pr; the manifest is read from the trusted root.", file=sys.stderr)
        return 2
    trusted_dir = a.trusted_root or a.root or "."
    data_dir = a.data_root or a.root or a.trusted_root or "."
    path = a.manifest or os.path.join(trusted_dir, ".botvaerk", "manifest.json")
    try:
        trusted = FsRoot(trusted_dir, repo=a.repo)
        root = SplitRoot(trusted, FsRoot(data_dir, repo=a.repo))
        mode = "token-only" if a.only_status_checks else "skip-token" if a.skip_status_checks else "all"
        if pr and not os.path.isfile(path):
            results = [Result("doctor.manifest", Status.SKIP, (BOOTSTRAP_NOTE,), "bootstrapping")]
            if mode != "token-only":
                results.append(rule_change_notice(trusted_dir, data_dir))
        else:
            text = mf.read_text(path, None if a.manifest else trusted_dir)
            known = [] if mode == "token-only" else [c.id for c in runner.discover(None)]  # built-in checks only; project code runs in a child
            results = diagnose(root, text, known, mode=mode)
            if mode != "token-only":
                results.append(rule_change_notice(trusted_dir, data_dir))
    except (mf.ManifestError, ConfigError, runner.RunnerError, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    owners = {r.check_id: DOCTOR_OWNER for r in results}
    md = report.markdown(results, owners)
    print(report.as_json(results, owners) if a.format == "json" else md)
    ci.write_summary("## Botværk doctor\n\n" + md)
    return 1 if any(r.status is Status.FAIL for r in results) else 0
