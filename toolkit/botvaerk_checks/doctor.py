"""doctor: check a project against its own manifest. No fixed list of project parts lives here."""
import argparse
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


def _result(rid, findings=(), evidence="", skip=False):
    status = Status.SKIP if skip else (Status.FAIL if findings else Status.PASS)
    return Result(rid, status, tuple(findings), evidence)


def check_stages(m):
    missing = [s for s in mf.STAGES if s not in m["stages"]]
    findings = [f"Stage '{s}' is not declared; add it to stages with used true, or used false and a reason." for s in missing]
    return _result("doctor.stages", findings, ", ".join(f"{s}={'used' if v['used'] else 'not used'}" for s, v in m["stages"].items()))


def check_part(part, kinds, root):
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
        return _result("doctor.inventory", ["inventory.json not found in this toolkit, so step coverage was not checked"], skip=True)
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


def diagnose(root, manifest_text, known_ids=(), inventory=INVENTORY):
    """Return the list of Results. Raises ManifestError for an unreadable or invalid manifest."""
    m = mf.loads(manifest_text)
    kinds = parts_pkg.registry()
    results = [_result("doctor.config", (), f"owner {root.config.owner or '(none)'}"), check_stages(m)]
    if root.config.owner and root.config.owner != m["owner"]:
        results[0] = _result("doctor.config", [f"Owner '{m['owner']}' in the manifest differs from '{root.config.owner}' in config.json; make them equal."])
    results += [check_part(p, kinds, root) for p in m["parts"]]
    results += check_groups(m["parts"], kinds, root)
    results += check_not_used(m)
    results.append(check_inventory(m, root, set(known_ids), inventory))
    return results


def main(argv):
    p = argparse.ArgumentParser(prog="botvaerk_checks doctor")
    p.add_argument("--root", default=".")
    p.add_argument("--manifest")
    p.add_argument("--repo")
    p.add_argument("--format", choices=["md", "json"], default="md")
    p.add_argument("--migrate", action="store_true")
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    if a.migrate:
        print("error: no migration exists; only manifest schema botvaerk-manifest/1 exists, so there is nothing to migrate from or to.", file=sys.stderr)
        return 2
    path = a.manifest or os.path.join(a.root, ".botvaerk", "manifest.json")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        root = FsRoot(a.root, repo=a.repo)
        known = [c.id for c in runner.discover(os.path.join(a.root, CHECK_DIR))]
        results = diagnose(root, text, known)
    except (mf.ManifestError, ConfigError, runner.RunnerError, OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    md = report.markdown(results)
    print(report.as_json(results) if a.format == "json" else md)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write("## Botværk doctor\n\n" + md)
    return 1 if any(r.status is Status.FAIL for r in results) else 0
