"""doctor: check a project against its own manifest. No fixed list of project parts lives here."""
import argparse
import dataclasses
import json
import os
import sys

from . import manifest as mf
from . import parts as parts_pkg
from . import report, runner
from .api import Result, Status
from .config import ConfigError
from .root import CHECK_DIR, FsRoot

INVENTORY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "inventory.json")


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
    if not os.path.isfile(path):
        why = str((m.get("not_used") or {}).get(INVENTORY_KEY, "")).strip()
        if why:
            return _result("doctor.inventory", [f"step coverage not checked, declared not_used '{INVENTORY_KEY}': {why}"], skip=True)
        return _result("doctor.inventory", ["inventory.json missing from the toolkit, so step coverage cannot be checked; "
                                            f"use a complete toolkit, or declare not_used '{INVENTORY_KEY}' with a reason"])
    with open(path, encoding="utf-8") as f:
        steps = json.load(f)["steps"]
    used = {s for s, v in m["stages"].items() if v["used"]}
    findings = []
    for s in steps:
        if s["kind"] != "D" or (s["stage"] != "any" and s["stage"] not in used):
            continue
        cid = s.get("check")
        if cid in known_ids or (cid and root.config.waiver(cid)) or root.config.waiver(s["id"]):
            continue
        findings.append(f"Step '{s['id']}' ({s['stage']}) has no registered check"
                        + (f" '{cid}'" if cid else "") + "; add the check or an owner waiver in .botvaerk/config.json.")
    return _result("doctor.inventory", findings, f"{len(steps)} steps, stages in use: {', '.join(sorted(used))}")


def _unique(results):
    """Report ids must be unique; a repeat gets '#2', '#3', ... appended."""
    seen, out = {}, []
    for r in results:
        seen[r.check_id] = seen.get(r.check_id, 0) + 1
        out.append(r if seen[r.check_id] == 1 else dataclasses.replace(r, check_id=f"{r.check_id}#{seen[r.check_id]}"))
    return out


def diagnose(root, manifest_text, known_ids=(), inventory=INVENTORY, mode="all"):
    """Return the list of Results. Raises ManifestError for an unreadable or invalid manifest.
    mode: "all"; "skip-token" (parts needing the token report SKIP, nothing reads the repo API);
    "token-only" (only those parts run, so no project code is executed)."""
    m = mf.loads(manifest_text)
    kinds = parts_pkg.registry()
    if mode == "token-only":
        kinds = {k: v for k, v in kinds.items() if getattr(v, "NEEDS_TOKEN", False)}
        m = {**m, "parts": [p for p in m["parts"] if p["kind"] in kinds]}
        return _unique([check_part(p, kinds, root) for p in m["parts"]] + check_groups(m["parts"], kinds, root))
    results = [_result("doctor.config", (), f"owner {root.config.owner or '(none)'}"), check_stages(m)]
    if root.config.owner and root.config.owner != m["owner"]:
        results[0] = _result("doctor.config", [f"Owner '{m['owner']}' in the manifest differs from '{root.config.owner}' in config.json; make them equal."])
    results += [check_part(p, kinds, root, mode) for p in m["parts"]]
    results += check_groups(m["parts"], kinds, root)
    results += check_not_used(m)
    results.append(check_inventory(m, root, set(known_ids), inventory))
    return _unique(results)


def main(argv):
    p = argparse.ArgumentParser(prog="botvaerk_checks doctor")
    p.add_argument("--root", default=".")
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
        print("error: no migration exists; only manifest schema botvaerk-manifest/1 exists, so there is nothing to migrate from or to.", file=sys.stderr)
        return 2
    path = a.manifest or os.path.join(a.root, ".botvaerk", "manifest.json")
    try:
        root = FsRoot(a.root, repo=a.repo)
        text = mf.read_text(path, None if a.manifest else a.root)
        mode = "token-only" if a.only_status_checks else "skip-token" if a.skip_status_checks else "all"
        known = [] if mode == "token-only" else [c.id for c in runner.discover(os.path.join(a.root, CHECK_DIR), root=a.root)]
        results = diagnose(root, text, known, mode=mode)
    except (mf.ManifestError, ConfigError, runner.RunnerError, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    md = report.markdown(results)
    print(report.as_json(results) if a.format == "json" else md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Botværk doctor\n\n" + md)
    return 1 if any(r.status is Status.FAIL for r in results) else 0
