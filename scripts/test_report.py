#!/usr/bin/env python3
"""Markdown test report for a commit range: CI per test level, QA per merged PR, gaps.

Usage:
  python3 scripts/test_report.py --repo OWNER/NAME --from REF --to REF --map profile-or-json
  python3 scripts/test_report.py --repo OWNER/NAME --from REF --to REF --run-id N --map ...
  python3 scripts/test_report.py --fixture file.json --map profile-or-json     (offline)
--run-id N: take the job list from the jobs of workflow run N (gh api repos/{repo}/actions/runs/N/jobs,
paginated) instead of the head commit's check runs. Use it when CI runs on pull_request only (the merge
commit then has no check runs) or when the checks run inside the release workflow as reusable jobs
(names like 'checks / checks'). A job still running shows PENDING. Test counts come from the job's
output when present, else n/a. Without --run-id, a head commit with zero check runs adds a Gaps line
asking for --run-id.
--map is a JSON file, or the project profile (.md) holding, under the heading '## Test jobs in CI map',
a fenced json block mapping each level to CI job (check run) names:
  {"unit": ["checks"], "integration": ["db tests"], "e2e": ["playwright"]}
Fixture keys: head_sha, check_runs, jobs (run jobs; used instead of check_runs), prs (list of {pr, issue, comments, pr_comments, events, repo_owner}).
Merged PRs in the range are resolved per commit via repos/{repo}/commits/{sha}/pulls; when that gives
nothing, the subject is parsed: squash '(#N)' at the end, or merge commit 'Merge pull request #N'.
A number that is not a pull request (404, e.g. '(#N)' naming an issue) is skipped and listed under Gaps.
Fixture may also hold 'gaps' (list of strings).
"""
import argparse
import json
import re
import sys

import stage_gates as sg

LEVELS = sg.LEVELS
SQUASH = re.compile(r"\(#(\d+)\)\s*$")
MERGE = re.compile(r"^Merge pull request #(\d+)\b")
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
    pick = lambda f: [r for r in runs if f((r.get("name") or "").lower())]
    return (exact or pick(lambda n: n.startswith(j + " ("))
            or pick(lambda n: n.endswith(" / " + j) or (" / " + j + " (") in n) or [None])[0]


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


def build_report(mapping, runs, head, rows, title="", extra_gaps=()):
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
    gaps = g1 + g2 + list(extra_gaps)
    lines += [f"- {g}" for g in gaps] or ["None."]
    return "\n".join(lines) + "\n"


def subject_pr_numbers(message):
    """PR numbers named by a commit subject: squash '(#N)' or 'Merge pull request #N'."""
    subject = (message.splitlines() or [""])[0]
    m = SQUASH.search(subject) or MERGE.search(subject)
    return [int(m.group(1))] if m else []


def commit_pr_numbers(repo, commit, api):
    """(numbers, from_subject). Prefer the commit->pulls API; fall back to the subject."""
    try:
        pulls = api(f"repos/{repo}/commits/{commit['sha']}/pulls")
    except SystemExit:
        pulls = None
    if isinstance(pulls, list) and pulls:
        return [p["number"] for p in pulls if p.get("merged_at") or p.get("state") == "closed"], False
    return subject_pr_numbers(commit["commit"]["message"]), True


def collect_prs(repo, commits, api, fetch):
    """Return (pr contexts, gaps). A number that is not a pull request never crashes the run."""
    prs, gaps, seen = [], [], set()
    for c in commits:
        nums, _ = commit_pr_numbers(repo, c, api)
        for n in nums:
            if n in seen:
                continue
            seen.add(n)
            try:
                prs.append(fetch(repo, n))
            except SystemExit as e:
                if "404" not in str(e):
                    raise
                gaps.append(f"#{n} referenced in a commit subject is not a pull request")
    return prs, gaps


def no_check_runs_gap(runs, head):
    return [f"no check runs on {head}: pass --run-id of the CI run to report"] if not runs else []


def from_github(repo, ref_from, ref_to, run_id=None):
    cmp_ = sg.gh_api(f"repos/{repo}/compare/{ref_from}...{ref_to}")
    head = sg.gh_api(f"repos/{repo}/commits/{ref_to}")["sha"]
    if run_id:
        runs = sg.gh_list(f"repos/{repo}/actions/runs/{run_id}/jobs", "jobs")
    else:
        runs = sg.gh_list(f"repos/{repo}/commits/{head}/check-runs", "check_runs")
    prs, gaps = collect_prs(repo, cmp_.get("commits", []), sg.gh_api, sg.fetch_pr_context)
    if not run_id:
        gaps = no_check_runs_gap(runs, head) + gaps
    return head, runs, prs, gaps


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", help="OWNER/NAME")
    ap.add_argument("--from", dest="ref_from", help="start of the range (exclusive): tag, branch or sha")
    ap.add_argument("--to", dest="ref_to", help="end of the range (inclusive): tag, branch or sha")
    ap.add_argument("--map", required=True, help="JSON file or project profile with '## Test jobs in CI map'")
    ap.add_argument("--run-id", type=int, help="workflow run whose jobs replace the head commit's check runs")
    ap.add_argument("--fixture", help="JSON file with head_sha, check_runs or jobs, prs (offline)")
    a = ap.parse_args(argv)
    mapping = load_map(a.map)
    if a.fixture:
        with open(a.fixture) as f:
            fx = json.load(f)
        head, prs, gaps = fx.get("head_sha"), fx.get("prs", []), list(fx.get("gaps", []))
        if "jobs" in fx:
            runs = fx["jobs"]
        else:
            runs = fx.get("check_runs", [])
            gaps = no_check_runs_gap(runs, head) + gaps
    elif a.repo and a.ref_from and a.ref_to:
        head, runs, prs, gaps = from_github(a.repo, a.ref_from, a.ref_to, a.run_id)
    else:
        ap.error("give --repo, --from and --to, or --fixture")
    title = f" {a.ref_from}..{a.ref_to}" if a.ref_from and a.ref_to else ""
    print(build_report(mapping, runs, head, [pr_row(i) for i in prs], title, gaps), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
