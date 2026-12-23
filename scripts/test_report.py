#!/usr/bin/env python3
"""Markdown test report for a commit range: CI per test level, QA per merged PR, gaps.

Usage:
  python3 scripts/test_report.py --repo OWNER/NAME --from REF --to REF --map profile-or-json
  python3 scripts/test_report.py --repo OWNER/NAME --from REF --to REF --run-id N --map ...
  python3 scripts/test_report.py --fixture file.json --map profile-or-json     (offline)
--run-id N: take the job list from the jobs of workflow run N (gh api repos/{repo}/actions/runs/N/jobs,
paginated) instead of the head commit's check runs. Repeat the flag or pass a comma list (--run-id 1,2) to
merge the jobs of several runs (a batch that dispatches check-*.yml runs separately).
--workflow-runs-for-sha: also list repos/{repo}/actions/runs?head_sha=<sha of --to> and merge the jobs of
the latest run of each workflow (older runs of the same workflow_id are skipped; combinable with --run-id).
Several jobs with the same name (for example 'check' in six workflows) are aggregated: any FAIL shows FAIL,
else any PENDING shows PENDING, else PASS. Rows of one level whose mapped names match the same jobs show once. Use it when CI runs on pull_request only (the merge
commit then has no check runs) or when the checks run inside the release workflow as reusable jobs
(names like 'checks / checks'). A job still running shows PENDING.
Tests column: GitHub check runs and Actions jobs carry no test results of their own, so counts are read
from text the job published: 'Ran N tests' / 'N passed, M failed' in output.title or output.summary, or in
the check run's annotations (fetched for the mapped jobs only). A job gets counts by emitting
`echo "::notice::Ran N tests"` (or a summary) as a step; counts of same-named jobs are added up. A job that
publishes nothing shows n/a: counting would mean downloading and parsing raw logs, which this script does not
do. Without --run-id, a head commit with zero check runs adds a Gaps line
asking for --run-id.
--map is a JSON file, or the project profile (.md) holding, under the heading '## Test jobs in CI map',
a fenced json block mapping each level to CI job (check run) names:
  {"unit": ["checks"], "integration": ["db tests"], "e2e": ["playwright"]}
Fixture keys: head_sha, check_runs, jobs (run jobs; used instead of check_runs), prs (list of {pr, issue, comments, pr_comments, events, repo_owner}).
Merged PRs in the range are resolved from the commit subject first (squash '(#N)' at the end, or merge commit
'Merge pull request #N'; no API call); repos/{repo}/commits/{sha}/pulls is called only for commits whose subject
names no PR. Lookups and per-PR fetches run concurrently (8 workers); PR numbers are de-duplicated. Over 200
commits or 100 distinct PRs the 100 most recent PRs are reported and a Gaps line says how many were skipped.
Progress goes to stderr; every gh call has stdin=DEVNULL and a 60 s timeout.
A number that is not a pull request (404, e.g. '(#N)' naming an issue) is skipped and listed under Gaps.
Fixture may also hold 'gaps' (list of strings).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_checks.checks.build_pr_closes import CLOSE  # noqa: E402
from botvaerk_checks.checks.build_pr_evidence import evidence_ok  # noqa: E402
from botvaerk_checks.lib import gates  # noqa: E402

LEVELS = gates.LEVELS
WAIVE_LABEL = "gate:waived"
SQUASH = re.compile(r"\(#(\d+)\)\s*$")
MERGE = re.compile(r"^Merge pull request #(\d+)\b")
MAP_HEAD = re.compile(r"^\s{0,3}#{1,6}\s+Test jobs in CI map\s*$", re.I | re.M)


GH_TIMEOUT = 60
MAX_WORKERS = 8
MAX_COMMITS = 200
MAX_PRS = 100
_START = time.monotonic()
_CALLS = 0
_LOCK = threading.Lock()


def progress(phase, commits=0, prs=0):
    """One progress line on stderr so a slow run is visible live."""
    print(f"[test_report] commits={commits} prs={prs} api_calls={_CALLS} "
          f"elapsed={time.monotonic() - _START:.1f}s {phase}".rstrip(), file=sys.stderr, flush=True)


def gh_api(path):
    global _CALLS
    with _LOCK:
        _CALLS += 1
    try:
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=GH_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise SystemExit(f"gh api {path} timed out after {GH_TIMEOUT}s")
    if r.returncode != 0:
        raise SystemExit(f"gh api {path} failed: {r.stderr.strip()}")
    return json.loads(r.stdout)


def gh_list(path, key=None):
    out, page = [], 1
    while True:
        data = gh_api(f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
        items = data.get(key, []) if key else data
        out += items
        if len(items) < 100:
            return out
        page += 1


def linked_issue_number(pr):
    nums = sorted(set(CLOSE.findall((pr or {}).get("body") or "")), key=int)
    return int(nums[0]) if nums else None


def fetch_pr_context(repo, pr_number, pr=None):
    pr = pr or gh_api(f"repos/{repo}/pulls/{pr_number}")
    ctx = {"repo_owner": repo.split("/")[0], "pr": pr}
    num = linked_issue_number(pr)
    ctx["issue"] = gh_api(f"repos/{repo}/issues/{num}") if num is not None else None
    ctx["comments"] = gh_list(f"repos/{repo}/issues/{num}/comments") if num is not None else []
    ctx["pr_comments"] = gh_list(f"repos/{repo}/issues/{pr['number']}/comments")
    ctx["events"] = gh_list(f"repos/{repo}/issues/{pr['number']}/events")
    if num is not None:
        ctx["events"] += gh_list(f"repos/{repo}/issues/{num}/events")
    return ctx


def label_names(obj):
    return {(l.get("name") if isinstance(l, dict) else l or "").lower() for l in (obj or {}).get("labels", [])}


def waiver(ctx):
    """Dict: present, by, valid (set by the repo owner), reason."""
    pr, issue = ctx.get("pr") or {}, ctx.get("issue") or {}
    if WAIVE_LABEL not in label_names(pr) | label_names(issue):
        return {"present": False}
    events = [e for e in ctx.get("events", []) if e.get("event") == "labeled"
              and ((e.get("label") or {}).get("name") or "").lower() == WAIVE_LABEL]
    events.sort(key=lambda e: e.get("created_at") or "")
    by = ((events[-1].get("actor") or {}).get("login") if events else None)
    owner = (ctx.get("repo_owner") or "").lower()
    valid = bool(by) and by.lower() == owner
    comments = [c for c in ctx.get("pr_comments", []) + ctx.get("comments", [])
                if by and (c.get("user") or {}).get("login", "").lower() == by.lower()]
    comments.sort(key=lambda c: c.get("created_at") or "")
    reason = (comments[-1].get("body") or "").strip() if comments else ""
    if not reason:
        reason = f"no comment; label added by event on {events[-1].get('created_at')}" if events else "no label event found"
    return {"present": True, "by": by or "unknown", "valid": valid, "reason": reason, "owner": ctx.get("repo_owner")}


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
    notes = "\n".join((a.get("message") or "") + " " + (a.get("title") or "") for a in out.get("annotations") or [])
    text = f"{out.get('title') or ''}\n{out.get('summary') or ''}\n{notes}"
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


def find_runs(runs, job):
    """Every run (job or check run) matching a mapped name: exact, else 'name (...)', else 'workflow / name'."""
    j = job.lower()
    pick = lambda f: [r for r in runs if f((r.get("name") or "").lower())]
    return (pick(lambda n: n == j) or pick(lambda n: n.startswith(j + " ("))
            or pick(lambda n: n.endswith(" / " + j) or (" / " + j + " (") in n))


def aggregate_status(matches):
    """Several runs of one name: any FAIL is FAIL, else any PENDING is PENDING, else SKIPPED if all skipped, else PASS."""
    if not matches:
        return "MISSING"
    sts = [job_status(r) for r in matches]
    for s in ("FAIL", "PENDING"):
        if s in sts:
            return s
    return "SKIPPED" if all(s == "SKIPPED" for s in sts) else "PASS"


def find_run(runs, job):
    """One representative run for a name: the failing one, else a pending one, else the first. None if no match."""
    matches = find_runs(runs, job)
    for want in ("FAIL", "PENDING"):
        for r in matches:
            if job_status(r) == want:
                return r
    return matches[0] if matches else None


def sum_counts(matches):
    total = {}
    for r in matches:
        for k, v in counts(r).items():
            total[k] = total.get(k, 0) + v
    return total


def parse_run_ids(values):
    """--run-id values (repeated and/or comma separated) -> unique ints in order."""
    out = []
    for v in values or []:
        for part in str(v).split(","):
            if part.strip() and int(part) not in out:
                out.append(int(part))
    return out


def run_ids_for_sha(repo, sha, lister):
    """Run ids for the sha, only the latest run of each workflow (an older run of the same workflow_id is superseded)."""
    runs = lister(f"repos/{repo}/actions/runs?head_sha={sha}", "workflow_runs")
    keep = {r["id"] for r in gates.latest_runs_per_workflow(runs)}
    return [r["id"] for r in runs if r["id"] in keep]


def jobs_for_runs(repo, run_ids, lister):
    """Jobs of all the runs merged into one list (a job id appears once)."""
    jobs, seen = [], set()
    for rid in run_ids:
        for j in lister(f"repos/{repo}/actions/runs/{rid}/jobs", "jobs"):
            if j.get("id") in seen:
                continue
            seen.add(j.get("id"))
            jobs.append(j)
    return jobs


def enrich_annotations(repo, runs, mapping, api):
    """Fetch annotations for mapped runs that show no counts yet but have annotations; they hold 'Ran N tests'."""
    names = [n for jobs in mapping.values() for n in jobs]
    for n in names:
        for r in find_runs(runs, n):
            out = r.setdefault("output", {})
            if counts(r) or not out.get("annotations_count") or "annotations" in out or not r.get("id"):
                continue
            out["annotations"] = api(f"repos/{repo}/check-runs/{r['id']}/annotations")


def level_table(mapping, runs):
    """Return (markdown lines, gaps)."""
    rows, gaps = ["| Level | CI job | Result | Tests |", "|---|---|---|---|"], []
    for level in LEVELS:
        jobs = mapping.get(level) or []
        if not jobs:
            rows.append(f"| {level} | (none mapped) | MISSING | - |")
            gaps.append(f"no CI job is mapped to the {level} level")
            continue
        shown = []
        for job in jobs:
            matches = find_runs(runs, job)
            ids = sorted(id(r) for r in matches)
            if matches and ids in shown:
                continue  # 'checks' and 'checks / checks' match the same jobs: one row
            shown.append(ids)
            st = aggregate_status(matches)
            c = sum_counts(matches)
            txt = ", ".join(f"{k} {v}" for k, v in c.items()) or "n/a"
            rows.append(f"| {level} | {job} | {st} | {txt} |")
            if st in ("MISSING", "FAIL", "PENDING", "SKIPPED"):
                gaps.append(f"{level} job '{job}' is {st} on the head commit")
    return rows, gaps


def pr_row(item):
    pr, issue, comments = item["pr"], item.get("issue"), item.get("comments", [])
    num = linked_issue_number(pr)
    plan_ok = issue is not None and not gates.check_test_plan(issue, comments)
    ev_ok = evidence_ok((pr or {}).get("body") or "")
    qa = gates.qa_summary(issue, comments, (pr or {}).get("body")) if issue is not None else {"verdict": "MISSING", "independent": None, "errs": []}
    verdict = qa["verdict"]
    if verdict == "PASS" and qa["errs"]:
        verdict = "FAIL"  # 'Overall: PASS' but a verdict, evidence or independence rule is broken
    indep = "n/a" if qa["independent"] is None else ("yes" if qa["independent"] else "no")
    w = waiver(item)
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


def build_report(mapping, runs, head, rows, title="", extra_gaps=(), unknown=()):
    lines = [f"# Test report{title}", "", f"Head commit: `{head or 'unknown'}`", "", "## Tests per level", ""]
    t, g1 = level_table(mapping, runs)
    lines += t + ["", "## Merged PRs", ""]
    if rows or unknown:
        p, g2 = pr_table(rows)
        lines += p + [f"| {u} | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN | UNKNOWN |" for u in unknown]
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


RETRY_SLEEPS = (2, 5)
RETRYABLE = re.compile(r"rate limit|\bHTTP 429\b|\bHTTP 5\d\d\b", re.I)
NOT_FOUND = re.compile(r"\bHTTP 404\b")


def first_line(e):
    return (str(e).strip().splitlines() or [type(e).__name__])[0]


def with_retry(fn, sleep=time.sleep):
    """Call fn(); retry up to 3 attempts on rate limit / 429 / 5xx (sleep 2 s then 5 s).

    Timeouts and every other error are raised at once.
    """
    for attempt in range(len(RETRY_SLEEPS) + 1):
        try:
            return fn()
        except (SystemExit, Exception) as e:
            text = str(e)
            if "timed out" in text or attempt == len(RETRY_SLEEPS) or not RETRYABLE.search(text):
                raise
            sleep(RETRY_SLEEPS[attempt])


def api_pr_numbers(repo, commit, api, sleep=time.sleep):
    """PR numbers for a commit: a 404 means none, any other error is raised for the caller to report."""
    try:
        pulls = with_retry(lambda: api(f"repos/{repo}/commits/{commit['sha']}/pulls"), sleep)
    except (SystemExit, Exception) as e:
        if NOT_FOUND.search(str(e)) and "timed out" not in str(e):
            return []
        raise
    if isinstance(pulls, list):
        return [p["number"] for p in pulls if p.get("merged_at") or p.get("state") == "closed"]
    return []


def collect_prs(repo, commits, api, fetch, sleep=time.sleep, unknown=None):
    """Return (pr contexts, gaps). A number that is not a pull request never crashes the run.

    Subjects first (no API call); commits/{sha}/pulls only for commits whose subject names no PR, unless
    the range has more than MAX_COMMITS commits. Lookups and fetches run concurrently, results in input order.
    Over MAX_PRS distinct PRs (or MAX_COMMITS commits) only the MAX_PRS most recent are fetched.
    """
    gaps = []
    unknown = [] if unknown is None else unknown  # failed lookups: UNKNOWN rows in the PR table
    per_commit = [subject_pr_numbers(c["commit"]["message"]) for c in commits]
    unnamed = [i for i, n in enumerate(per_commit) if not n]
    too_many_commits = len(commits) > MAX_COMMITS
    if unnamed and not too_many_commits:
        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            def lookup(i):
                try:
                    return api_pr_numbers(repo, commits[i], api, sleep)
                except (SystemExit, Exception) as e:
                    if "timed out" in str(e):
                        raise
                    return e

            found = list(pool.map(lookup, unnamed))
        for i, nums in zip(unnamed, found):
            if isinstance(nums, BaseException):
                gaps.append(f"commit {commits[i]['sha'][:7]}: PR lookup failed ({first_line(nums)})")
                unknown.append(f"commit {commits[i]['sha'][:7]}")
                nums = []
            per_commit[i] = nums
    ordered, seen = [], set()
    for nums in per_commit:
        for n in nums:
            if n not in seen:
                seen.add(n)
                ordered.append(n)
    progress("resolved", commits=len(commits), prs=len(ordered))
    skipped = max(0, len(ordered) - MAX_PRS)
    if too_many_commits or skipped:
        ordered = ordered[len(ordered) - min(len(ordered), MAX_PRS):]
        note = (f"range has {len(commits)} commits and {len(seen)} distinct PRs (caps: {MAX_COMMITS} commits, "
                f"{MAX_PRS} PRs): reported the {MAX_PRS} most recent PRs, skipped {skipped}")
        if too_many_commits and unnamed:
            note += f"; {len(unnamed)} commits without a PR in the subject were not looked up"
        gaps.append(note)

    def one(n):
        try:
            return with_retry(lambda: fetch(repo, n), sleep)
        except (SystemExit, Exception) as e:
            if "timed out" in str(e):
                raise
            return None if NOT_FOUND.search(str(e)) else e

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        results = list(pool.map(one, ordered))
    prs = []
    for n, r in zip(ordered, results):
        if r is None:
            gaps.append(f"#{n} referenced in a commit subject is not a pull request")
        elif isinstance(r, BaseException):
            gaps.append(f"PR #{n}: lookup failed ({first_line(r)})")
            unknown.append(f"#{n}")
        else:
            prs.append(r)
    progress("fetched", commits=len(commits), prs=len(prs))
    return prs, gaps


def no_check_runs_gap(runs, head):
    return [f"no check runs on {head}: pass --run-id of the CI run to report"] if not runs else []


def compare_commits(repo, ref_from, ref_to, api):
    """(commits, total_commits) of the range. Paged: without per_page/page the compare API stops at 250 commits."""
    commits, page = [], 1
    while True:
        data = api(f"repos/{repo}/compare/{ref_from}...{ref_to}?per_page=100&page={page}")
        items = data.get("commits", [])
        commits += items
        if len(items) < 100:
            return commits, data.get("total_commits") or 0
        page += 1


def from_github(repo, ref_from, ref_to, run_ids=(), mapping=None, runs_for_sha=False, unknown=None):
    commits, total = compare_commits(repo, ref_from, ref_to, gh_api)
    progress("compare", commits=len(commits))
    head = gh_api(f"repos/{repo}/commits/{ref_to}")["sha"]
    ids = list(run_ids)
    if runs_for_sha:
        ids += [i for i in run_ids_for_sha(repo, head, gh_list) if i not in ids]
    if ids:
        runs = jobs_for_runs(repo, ids, gh_list)
    else:
        runs = gh_list(f"repos/{repo}/commits/{head}/check-runs", "check_runs")
    progress("jobs", commits=len(commits))
    if mapping:
        enrich_annotations(repo, runs, mapping, gh_api)
        progress("annotations", commits=len(commits))
    prs, gaps = collect_prs(repo, commits, gh_api, fetch_pr_context, unknown=unknown)
    if total > len(commits):
        gaps.append(f"the compare API lists {len(commits)} of {total} commits; the rest are not covered")
    if runs_for_sha and not ids:
        gaps = [f"no workflow runs found for {head}"] + gaps
    if not ids:
        gaps = no_check_runs_gap(runs, head) + gaps
    return head, runs, prs, gaps


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--repo", help="OWNER/NAME")
    ap.add_argument("--from", dest="ref_from", help="start of the range (exclusive): tag, branch or sha")
    ap.add_argument("--to", dest="ref_to", help="end of the range (inclusive): tag, branch or sha")
    ap.add_argument("--map", required=True, help="JSON file or project profile with '## Test jobs in CI map'")
    ap.add_argument("--run-id", action="append", metavar="N[,N...]",
                    help="workflow run whose jobs replace the head commit's check runs; repeat or comma-separate to merge runs")
    ap.add_argument("--workflow-runs-for-sha", action="store_true",
                    help="also merge the jobs of every workflow run for the head sha of --to (actions/runs?head_sha=)")
    ap.add_argument("--fixture", help="JSON file with head_sha, check_runs or jobs, prs (offline)")
    a = ap.parse_args(argv)
    mapping = load_map(a.map)
    unknown = []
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
        head, runs, prs, gaps = from_github(a.repo, a.ref_from, a.ref_to, parse_run_ids(a.run_id), mapping,
                                             a.workflow_runs_for_sha, unknown)
    else:
        ap.error("give --repo, --from and --to, or --fixture")
    title = f" {a.ref_from}..{a.ref_to}" if a.ref_from and a.ref_to else ""
    print(build_report(mapping, runs, head, [pr_row(i) for i in prs], title, gaps, unknown), end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
