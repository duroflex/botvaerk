#!/usr/bin/env python3
"""Markdown test report for a commit range: CI per test level, QA per merged PR, gaps.

Usage:
  python3 scripts/test_report.py --repo OWNER/NAME --from REF --to REF --map profile-or-json
  python3 scripts/test_report.py --fixture file.json --map profile-or-json     (offline)
--map is a JSON file, or the project profile (.md) holding, under the heading '## Test jobs in CI map',
a fenced json block mapping each level to CI job (check run) names:
  {"unit": ["checks"], "integration": ["db tests"], "e2e": ["playwright"]}
Fixture keys: head_sha, check_runs, prs (list of {pr, issue, comments, pr_comments, events, repo_owner}).
Merged PRs in the range come from squash commit subjects ending in '(#N)'.
"""
import argparse
import json
import re
import sys

import stage_gates as sg

LEVELS = sg.LEVELS
SQUASH = re.compile(r"\(#(\d+)\)\s*$")
MAP_HEAD = re.compile(r"^\s{0,3}#{1,6}\s+Test jobs in CI map\s*$", re.I | re.M)


def load_map(path):
    with open(path) as f:
        text = f.read()
    if not path.endswith(".md"):
        return json.loads(text)
    m = MAP_HEAD.search(text)
    if not m:
        raise SystemExit(f"{path}: no '## Test jobs in CI map' heading")
    rest = text[m.end():]
    nxt = re.search(r"^\s{0,3}#{1,6}\s", rest, re.M)
    block = re.search(r"```json\s*\n(.*?)\n\s*```", rest[:nxt.start()] if nxt else rest, re.S)
    if not block:
        raise SystemExit(f"{path}: no fenced json block under '## Test jobs in CI map'")
    return json.loads(block.group(1))


def counts(run):
    out = run.get("output") or {}
    text = f"{out.get('title') or ''}\n{out.get('summary') or ''}"
    found = {}
    m = re.search(r"Ran (\d+) tests?", text, re.I)
    if m:
        found["total"] = int(m.group(1))
    for key, pat in (("passed", r"(\d+)\s+passed"), ("failed", r"(\d+)\s+failed"), ("skipped", r"(\d+)\s+skipped")):
        m = re.search(pat, text, re.I)
        if m:
            found[key] = int(m.group(1))
    if "total" not in found and "passed" in found:
        found["total"] = found["passed"] + found.get("failed", 0) + found.get("skipped", 0)
    if "total" not in found:
        m = re.search(r"(\d+)\s+tests?\b", text, re.I)
        if m:
            found["total"] = int(m.group(1))
    return found


def job_status(run):
    if run is None:
        return "MISSING"
    if run.get("status") not in (None, "completed"):
        return "PENDING"
    c = run.get("conclusion")
    if c == "success":
        return "PASS"
    if c in ("skipped", "neutral"):
        return "SKIPPED"
    return "FAIL"


def find_run(runs, job):
    j = job.lower()
    exact = [r for r in runs if (r.get("name") or "").lower() == j]
    return (exact or [r for r in runs if (r.get("name") or "").lower().startswith(j + " (")] or [None])[0]


def level_table(mapping, runs):
    """Return (markdown lines, gaps)."""
    rows, gaps = ["| Level | CI job | Result | Tests |", "|---|---|---|---|"], []
    for level in LEVELS:
        jobs = mapping.get(level) or []
        if not jobs:
            rows.append(f"| {level} | (none mapped) | MISSING | - |")
            gaps.append(f"no CI job is mapped to the {level} level")
            continue
        for job in jobs:
            run = find_run(runs, job)
            st = job_status(run)
            c = counts(run) if run else {}
            txt = ", ".join(f"{k} {v}" for k, v in c.items()) or "n/a"
            rows.append(f"| {level} | {job} | {st} | {txt} |")
            if st in ("MISSING", "FAIL", "PENDING", "SKIPPED"):
                gaps.append(f"{level} job '{job}' is {st} on the head commit")
    return rows, gaps


def pr_row(item):
    pr, issue, comments = item["pr"], item.get("issue"), item.get("comments", [])
    num = sg.linked_issue_number(pr)
    plan_ok = issue is not None and not sg.check_test_plan(issue, comments)
    ev_ok = not sg.check_evidence(pr)
    qa = sg.qa_summary(issue, comments) if issue is not None else {"verdict": "MISSING", "independent": None, "errs": []}
    verdict = qa["verdict"]
    if verdict == "PASS" and qa["errs"]:
        verdict = "FAIL"  # 'Overall: PASS' but a verdict, evidence or independence rule is broken
    indep = "n/a" if qa["independent"] is None else ("yes" if qa["independent"] else "no")
    w = sg.waiver(item)
    return {"pr": pr.get("number"), "issue": num, "plan": plan_ok, "evidence": ev_ok, "verdict": verdict,
            "independent": indep, "waived": w if w.get("present") and w.get("valid") else None,
            "title": pr.get("title") or ""}


def pr_table(rows):
    yn = lambda b: "yes" if b else "no"
    out = ["| PR | Issue | Test plan | Evidence | QA verdict | QA independent |", "|---|---|---|---|---|---|"]
    gaps = []
    for r in rows:
        iss = f"#{r['issue']}" if r["issue"] else "none"
        out.append(f"| #{r['pr']} | {iss} | {yn(r['plan'])} | {yn(r['evidence'])} | {r['verdict']} | {r['independent']} |")
        why = []
        if not r["issue"]:
            why.append("no linked issue")
        if not r["plan"]:
            why.append("no valid test plan")
        if not r["evidence"]:
            why.append("no evidence")
        if r["verdict"] != "PASS":
            why.append(f"QA {r['verdict']}")
        if r["independent"] == "no":
            why.append("QA not independent")
        if why:
            note = f" (waived by {r['waived']['by']})" if r["waived"] else ""
            gaps.append(f"PR #{r['pr']}: " + ", ".join(why) + note)
    return out, gaps


def build_report(mapping, runs, head, rows, title=""):
    lines = [f"# Test report{title}", "", f"Head commit: `{head or 'unknown'}`", "", "## Tests per level", ""]
    t, g1 = level_table(mapping, runs)
    lines += t + ["", "## Merged PRs", ""]
    if rows:
        p, g2 = pr_table(rows)
        lines += p
    else:
        lines.append("No merged PRs found in the range.")
        g2 = []
    lines += ["", "## Gaps", ""]
    gaps = g1 + g2
    lines += [f"- {g}" for g in gaps] or ["None."]
    return "\n".join(lines) + "\n"


def from_github(repo, ref_from, ref_to):
    cmp_ = sg.gh_api(f"repos/{repo}/compare/{ref_from}...{ref_to}")
    head = sg.gh_api(f"repos/{repo}/commits/{ref_to}")["sha"]
    runs = sg.gh_list(f"repos/{repo}/commits/{head}/check-runs", "check_runs")
    prs, seen = [], set()
    for c in cmp_.get("commits", []):
        m = SQUASH.search(c["commit"]["message"].splitlines()[0])
        if m and int(m.group(1)) not in seen:
            seen.add(int(m.group(1)))
            prs.append(sg.fetch_pr_context(repo, int(m.group(1))))
    return head, runs, prs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", help="OWNER/NAME")
    ap.add_argument("--from", dest="ref_from", help="start of the range (exclusive): tag, branch or sha")
    ap.add_argument("--to", dest="ref_to", help="end of the range (inclusive): tag, branch or sha")
    ap.add_argument("--map", required=True, help="JSON file or project profile with '## Test jobs in CI map'")
    ap.add_argument("--fixture", help="JSON file with head_sha, check_runs, prs (offline)")
    a = ap.parse_args(argv)
    mapping = load_map(a.map)
    if a.fixture:
        with open(a.fixture) as f:
            fx = json.load(f)
        head, runs, prs = fx.get("head_sha"), fx.get("check_runs", []), fx.get("prs", [])
    elif a.repo and a.ref_from and a.ref_to:
        head, runs, prs = from_github(a.repo, a.ref_from, a.ref_to)
    else:
        ap.error("give --repo, --from and --to, or --fixture")
    title = f" {a.ref_from}..{a.ref_to}" if a.ref_from and a.ref_to else ""
    print(build_report(mapping, runs, head, [pr_row(i) for i in prs], title), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
