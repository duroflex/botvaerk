#!/usr/bin/env python3
"""Write docs/proof.md from what really ran in this repository.

For every check of the engine: the newest run of `PR: Own checks` or `PR: Checks` whose log shows it as PASS, FAIL or WARN,
"does not fit" with the reason from .botvaerk/config.json, or "not seen yet". A few figures come with the date they were read.
The stories and known limits are hand-kept in scripts/proof_template.md.

    python3 scripts/proof_page.py                    # print the page
    python3 scripts/proof_page.py --write            # write docs/proof.md
    python3 scripts/proof_page.py --offline FILE     # read a saved JSON answer instead of the code host (tests)
"""
import argparse
import datetime
import json
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "toolkit"))

from botvaerk_checks import runner  # noqa: E402
from botvaerk_forge import ForgeError, login_token, open_forge  # noqa: E402
from botvaerk_forge.fake import FakeForge  # noqa: E402

REPO = "duroflex/botvaerk"
# Newest finished runs read per workflow. Reading stops early once every check that fits has a result.
LIMITS = {"pr-own-checks.yml": 30, "pr-checks.yml": 10}
TESTS_WORKFLOW = "pr-checks.yml"
VERDICTS = ("PASS", "FAIL", "WARN")
STAMP = re.compile(r"^\ufeff?\d{4}-\d\d-\d\dT[\d:.]+Z ")
CELL = re.compile(r"(?<!\\)\|")


def segments(log):
    """(command, output lines) of every `run:` step of a job log."""
    found, header = [], False
    for raw in log.splitlines():
        line = STAMP.sub("", raw)
        if line.startswith("##[group]Run "):
            found.append(([line[len("##[group]Run "):]], []))
            header = True
        elif header and line.startswith("##[endgroup]"):
            header = False
        elif found:
            found[-1][0 if header else 1].append(line)
    return [("\n".join(command), output) for command, output in found]


def verdicts(log):
    """{check id: verdict} of the engine's report tables. Only steps that ran the engine count: tests print tables too."""
    found = {}
    for command, output in segments(log):
        if "botvaerk_checks run" not in command:
            continue
        for line in output:
            cells = [c.strip() for c in CELL.split(line)]
            if line.startswith("| ") and len(cells) > 4 and cells[3] in VERDICTS:
                found[cells[1]] = cells[3]
    return found


def tests_run(log):
    """Tests counted from the last `Ran N tests` line of every unittest step."""
    total = 0
    for command, output in segments(log):
        if "-m unittest" in command:
            counts = [m.group(1) for m in (re.match(r"Ran (\d+) tests? in ", line) for line in output) if m]
            total += int(counts[-1]) if counts else 0
    return total


def read_jobs(forge, run):
    """(job, log) of every job of a run that has a log."""
    for job in forge.run_jobs(run["id"]):
        if job.get("conclusion") == "skipped":
            continue
        try:
            yield job, forge.job_log(job["id"])
        except ForgeError as e:
            if e.status not in (404, 410):   # logs are deleted after a while
                raise


def collect(forge, wanted):
    """The newest verdict of each check and the figures. `wanted`: the ids that should have a run."""
    runs = [(name, run) for name, limit in LIMITS.items() for run in forge.workflow_runs(name, limit)]
    runs.sort(key=lambda r: r[1]["created_at"], reverse=True)
    seen, tests = {}, None
    for name, run in runs:
        needs_tests = tests is None and name == TESTS_WORKFLOW and run.get("conclusion") == "success"
        if not needs_tests and tests is not None and set(wanted) <= set(seen):
            break
        total = 0
        for job, log in read_jobs(forge, run):
            for check, verdict in verdicts(log).items():
                seen.setdefault(check, (verdict, run["created_at"][:10], job["html_url"]))
            total += tests_run(log)
        if needs_tests and total:
            tests = (total, run["created_at"][:10], run["html_url"])
    return {"verdicts": seen, "tests": tests, "merged": forge.count_merged_prs(), "runs": forge.count_runs()}


def render(data, ids, does_not_fit, template, today):
    seen = data["verdicts"]
    rows = ["| Check | Newest verdict here |", "|---|---|"]
    for i in ids:
        if i in does_not_fit:
            text = "does not fit: " + does_not_fit[i].replace("|", "\\|")
        elif i in seen:
            verdict, date, url = seen[i]
            text = f"[{verdict}, {date}]({url})"
        else:
            text = "not seen yet"
        rows.append(f"| `{i}` | {text} |")
    tests = data["tests"]
    figures = [f"Read on {today}.", "", "| What | Figure |", "|---|---|",
               f"| Pull requests merged | {data['merged']} |", f"| Workflow runs | {data['runs']} |",
               f"| Tests in one run | [{tests[0]}, {tests[1]}]({tests[2]}) |" if tests else "| Tests in one run | not seen yet |",
               f"| Checks in the engine | {len(ids)}, of which {sum(i in does_not_fit for i in ids)} do not fit this repository |"]
    return template.replace("{figures}", "\n".join(figures)).replace("{checks}", "\n".join(rows))


def saved(path):
    """(forge, date) over a saved answer: {date, merged, runs, history: {workflow: [run]}, jobs: {run id: [job]}, logs: {job id: text}}."""
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    forge = FakeForge(repo=REPO, jobs={int(k): v for k, v in d["jobs"].items()})
    forge.history, forge.logs = d["history"], {int(k): v for k, v in d["logs"].items()}
    forge.merged_total, forge.run_total = d["merged"], d["runs"]
    return forge, d["date"]


def main(argv=None):
    p = argparse.ArgumentParser(prog="proof_page.py", description=__doc__.split("\n")[0])
    p.add_argument("--write", action="store_true", help="write docs/proof.md instead of printing")
    p.add_argument("--offline", metavar="FILE", help="read a saved JSON answer instead of the code host")
    args = p.parse_args(argv)
    if args.offline:
        forge, today = saved(args.offline)
    else:
        forge, today = open_forge(REPO, login_token()), datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    with open(os.path.join(ROOT, ".botvaerk", "config.json"), encoding="utf-8") as f:
        does_not_fit = json.load(f).get("does_not_fit", {})
    ids = [c.id for c in runner.discover(os.path.join(ROOT, ".botvaerk", "checks"), ROOT)]
    with open(os.path.join(ROOT, "scripts", "proof_template.md"), encoding="utf-8") as f:
        template = f.read()
    page = render(collect(forge, [i for i in ids if i not in does_not_fit]), ids, does_not_fit, template, today)
    if not args.write:
        sys.stdout.write(page)
        return 0
    with open(os.path.join(ROOT, "docs", "proof.md"), "w", encoding="utf-8") as f:
        f.write(page)
    print("wrote docs/proof.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
