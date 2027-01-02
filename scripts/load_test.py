#!/usr/bin/env python3
"""Load test: do more agents land more changes per hour, and what do they cost? Standard library only.

  prepare  file the eight changes of one run in a private test repository and say which agent gets which
  measure  read the run's issues and PRs and print its numbers as JSON
  page     write the page from the saved results, one `<run>.json` per run

Prepare all runs of one version from the same checkout of this repository (its version and commit are recorded in the
issues), and start the agents right after `prepare`: the run's clock starts when the first issue is filed. Each run has
its own folder, `load_test/<run>/`, so one test repository serves all runs.
Environment: GITHUB_TOKEN, else the sign-in of the host's own command line tool.
"""
import argparse
import http.client
import json
import os
import re
import statistics
import subprocess
import sys

import flow_report  # puts toolkit/ on the path; its measure of where a PR waited is used as it is

from botvaerk_checks.checks.build_pr_closes import CLOSE  # noqa: E402
from botvaerk_checks.lib import waits  # noqa: E402
from botvaerk_checks.lib.flow import ts  # noqa: E402
from botvaerk_forge import ForgeError, ci, open_forge  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
REPO = re.compile(r"[\w.-]+/[\w.-]+")
RUN = re.compile(r"[a-z0-9][a-z0-9._-]{0,39}")
MARK = re.compile(r"<!-- botvaerk:load-test (\{.*?\}) -->")
SETUP = ("model", "reviewer", "setup")  # what has to be the same for a fair comparison
STAGES = ("waiting to start", "building", "waiting for CI", "waiting for review", "waiting to merge")
AGENTS = (1, 2, 4)
# (file name, what the one function must do); each change stands alone
CHANGES = (
    ("clamp", "`clamp(value, low, high)` returns `value` kept between `low` and `high`."),
    ("chunks", "`chunks(items, size)` returns the list cut into lists of `size`; the last one may be shorter."),
    ("is_leap_year", "`is_leap_year(year)` tells whether `year` is a leap year in the Gregorian calendar."),
    ("word_count", "`word_count(text)` returns how often each word occurs, ignoring case."),
    ("run_length", "`run_length(text)` returns (character, count) for each run of equal characters."),
    ("digit_sum", "`digit_sum(number)` returns the sum of the digits of a whole number, ignoring its sign."),
    ("unique", "`unique(items)` returns the items without repeats, in the order they first appear."),
    ("snake_case", "`snake_case(text)` turns words split by spaces or hyphens into lower case joined by `_`."),
)


class Refused(Exception):
    """A request this script will not carry out."""


def git(*args, root=ROOT):
    """The output of a git command in `root`, or "" when it fails."""
    try:
        return subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def own_repos(root=ROOT):
    """The repositories ("owner/name", lower case) that the checkout of this script has as remotes."""
    urls = (line.split()[1] for line in git("remote", "-v", root=root).splitlines())
    found = (re.search(r"[/:]([^/:]+/[^/]+?)(?:\.git)?/?$", u) for u in urls)
    return {m.group(1).lower() for m in found if m}


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def source_version(root=ROOT):
    """{"version", "commit"} of the Botværk checkout this script is in; None for what cannot be read.
    The version is the plugin's, which releases count up; without a plugin it is the toolkit's."""
    try:
        version = json.loads(read(os.path.join(root, "plugins", "botvaerk", ".claude-plugin", "plugin.json")))["version"]
    except (ValueError, KeyError, TypeError):
        version = read(os.path.join(root, "toolkit", "VERSION")).strip()
    return {"version": version or None, "commit": git("rev-parse", "HEAD", root=root) or None}


def label(run):
    return f"load-test:{run}"


def run_issues(forge, run):
    """{change: (issue, mark)} of the run; of two issues for one change the older counts."""
    found = {}
    for issue in sorted(forge.list_issues("all", label(run)), key=lambda i: i["number"]):
        m = MARK.search(issue.get("body") or "")
        if "pull_request" in issue or not m:
            continue
        mark = json.loads(m.group(1))
        if mark.get("run") == run:
            found.setdefault(mark["change"], (issue, mark))
    return found


def issue_text(run, slug, task, mark):
    folder = f"load_test/{run}"
    return (f"Made-up change for a load test. Add one function, {task}\n\n"
            f"Add only `{folder}/{slug}.py` with the function and `{folder}/test_{slug}.py` with its unit test "
            "(plus a changelog fragment if this repository asks for one). Change nothing else, and do not read the "
            "folders of other runs.\n\n"
            f"## Acceptance criteria\n- [ ] AC1: the function does what is said above.\n\n"
            f"## Test plan\n- AC1: unit (`python3 -m unittest discover -s {folder}`)\n\n"
            # < and > stay out of the comment, so that no note can end it
            f"<!-- botvaerk:load-test {json.dumps(mark).replace('<', chr(92) + 'u003c').replace('>', chr(92) + 'u003e')} -->")


def prepare(forge, run, agents, dry_run, out, source=None, own=None, setup=None):
    """File what is missing of the run's issues. `source` and `own` default to those of this checkout."""
    if forge.repo.lower() in (own_repos() if own is None else own) or forge.file_text("scripts/load_test.py") is not None:
        raise Refused(f"{forge.repo} is the repository this script lives in; use a test repository")
    if not forge.is_private():
        raise Refused(f"{forge.repo} is public; use a private test repository")
    found = run_issues(forge, run)
    others = {mark.get("agents") for _, mark in found.values()} - {agents}
    if others:
        raise Refused(f"run {run} was prepared for {', '.join(map(str, others))} agents; pick another run name")
    first = next((m for _, m in found.values()), None)
    setup = {k: (setup or {}).get(k) for k in SETUP}
    changed = [k for k in SETUP if first and setup[k] is not None and setup[k] != first.get(k)]
    if changed:
        raise Refused(f"run {run} was prepared with another {', '.join(changed)}; pick another run name")
    source = first or {**(source or source_version()), **setup}  # one version and setup per run
    if not dry_run and len(found) < len(CHANGES):
        forge.create_label(label(run), "ededed", "Load test run")
    for n, (slug, task) in enumerate(CHANGES):
        agent = n % agents + 1
        if slug in found:
            shown = f"#{found[slug][0]['number']}"
        elif dry_run:
            shown = "would file"
        else:
            mark = {"run": run, "change": slug, "agents": agents, "agent": agent,
                    **{k: source.get(k) for k in ("version", "commit", *SETUP)}}
            issue = forge.create_issue(f"Load test {run}: add {slug}", issue_text(run, slug, task, mark), [label(run)])
            shown = f"#{issue['number']}"
        print(f"agent {agent}: {shown} {slug}", file=out)


def closes(pr, number):
    """Whether the PR is the work for issue `number`: its text closes it, or its branch names it."""
    return str(number) in CLOSE.findall(pr.get("body") or "") or bool(
        re.search(rf"(^|/)(feat|fix)-{number}-", (pr.get("head") or {}).get("ref") or ""))


def token_total(data, agents):
    """Total tokens from `{"total": n}` or `{"per_agent": [n, ...]}` (one per agent). None when not all is known."""
    def count(v):
        if v is not None and (type(v) is not int or v < 0):
            raise Refused(f"not a token count: {v!r}")
        return v

    if not isinstance(data, dict) or set(data) not in ({"total"}, {"per_agent"}):
        raise Refused('the tokens file holds {"total": n} or {"per_agent": [n, ...]}')
    if "total" in data:
        return count(data["total"])
    if not isinstance(data["per_agent"], list):
        raise Refused("per_agent is a list")
    each = [count(v) for v in data["per_agent"]]
    return sum(each) if len(each) == agents and None not in each else None


def same(marks, key):
    """The one value all marks agree on, else None."""
    values = {m.get(key) for m in marks}
    return values.pop() if len(values) == 1 else None


def minutes_of(forge, pr, start, attempts):
    """{stage: minutes or None} of one merged PR. `attempts` are all PRs for its issue; the first work on it is the first
    commit of the merged one or the first of them to be opened."""
    p = flow_report.pr_phases(forge, waits, pr)
    checks = waits.check_minutes(forge.commit_check_runs(pr["head"]["sha"], first_page_only=True))
    merge = None if p["hand-over"] is None or p["merge"] is None else p["hand-over"] + p["merge"]
    dates = [((c.get("commit") or {}).get("author") or {}).get("date") for c in forge.pr_commits(pr["number"])]
    wait = None
    if any(dates):
        first = min(ts(d) for d in [*dates, *(a.get("created_at") for a in attempts)] if d)
        wait = (first - ts(start)).total_seconds() / 60
    return dict(zip(STAGES, (wait if wait is not None and wait >= 0 else None, p["build"], checks, p["review"], merge)))


def measure(forge, run, tokens=None):
    """The run's numbers. `tokens` is the content of the tokens file, or None."""
    found = run_issues(forge, run)
    if not found:
        raise Refused(f"no issues of run {run} in {forge.repo}")
    marks = [mark for _, mark in found.values()]
    base = forge.default_branch()
    prs = forge.list_prs("all")
    merged = sorted((p for p in prs if p.get("merged_at") and (p.get("base") or {}).get("ref") == base),
                    key=lambda p: ts(p["merged_at"]))
    start = min((i["created_at"] for i, _ in found.values()), key=ts)
    landed, unlanded, over, ends, measured = 0, [], len(found) == len(CHANGES), [], []
    for slug, _ in CHANGES:
        if slug not in found:
            unlanded.append({"change": slug, "issue": None, "state": "not filed"})
            continue
        issue = found[slug][0]
        pr = next((p for p in merged if closes(p, issue["number"])), None)
        if pr:
            landed += 1
            ends.append(pr["merged_at"])
            measured.append(minutes_of(forge, pr, start, [p for p in prs if closes(p, issue["number"])]))
            continue
        unlanded.append({"change": slug, "issue": issue["number"], "state": issue["state"]})
        if issue["state"] == "closed" and issue.get("closed_at"):
            ends.append(issue["closed_at"])
        else:
            over = False  # still being worked on: the run has no end yet
    end = max(ends, key=ts) if over else None
    hours = (ts(end) - ts(start)).total_seconds() / 3600 if end else 0
    agents = same(marks, "agents")
    total = None if tokens is None else token_total(tokens, agents)
    known = {s: [m[s] for m in measured if m[s] is not None] for s in STAGES}
    return {"run": run, "agents": agents, "version": same(marks, "version"), "commit": same(marks, "commit"),
            **{k: same(marks, k) for k in SETUP},
            "start": start, "end": end, "planned": len(CHANGES), "landed": landed, "unlanded": unlanded,
            "changes_per_hour": round(landed / hours, 2) if hours > 0 else None,
            "median_minutes": {s: round(statistics.median(v), 1) if v else None for s, v in known.items()},
            "measured_changes": {s: len(v) for s, v in known.items()},
            "tokens": total, "tokens_per_landed_change": round(total / landed) if total is not None and landed else None}


def load_results(folder):
    results = []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if not name.endswith(".json"):
            continue
        try:
            r = json.loads(read(os.path.join(folder, name)))
            if not (isinstance(r, dict) and isinstance(r["median_minutes"], dict)
                    and {"run", "agents", "version", "commit", "start", "planned", "landed",
                         "changes_per_hour", "tokens_per_landed_change"} <= set(r)):
                raise ValueError
        except (ValueError, KeyError):
            raise Refused(f"{name} is not a result of `measure`") from None
        results.append(r)
    return results


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


def ratio(a, b):
    return a / b if a is not None and b else None


def summary(runs):
    """One table row of the runs of one version and agent count: the known values of each number, and the setups."""
    def known(values):
        return [v for v in values if v is not None]

    return {"runs": len(runs), "landed": sum(r["landed"] for r in runs), "planned": sum(r["planned"] for r in runs),
            "rate": known(r["changes_per_hour"] for r in runs),
            "tokens": known(r["tokens_per_landed_change"] for r in runs),
            "stages": [known(r["median_minutes"].get(s) for r in runs) for s in STAGES],
            **{k: {r.get(k) for r in runs} for k in SETUP}}


def versions(results):
    """[(name, {agents: summary})] of the measured versions, the oldest first."""
    groups = {}
    for r in results:
        groups.setdefault((r["version"], r["commit"]), []).append(r)
    ordered = sorted(groups.items(), key=lambda g: min((ts(r["start"]) for r in g[1] if r["start"]), default=ts("9999-12-31T00:00:00+00:00")))
    out = []
    for (version, commit), runs in ordered:
        name = f"Version {version or 'unknown'} (commit {commit[:10] if commit else 'unknown'})"
        counts = {r["agents"] for r in runs if r["agents"]}
        out.append((name, {n: summary([r for r in runs if r["agents"] == n]) for n in counts}))
    return out


def shown(value, pattern="{:.1f}"):
    return "-" if value is None else pattern.format(value)


def spread(values, pattern="{:.1f}"):
    """The median, and with more than one known value the lowest and highest."""
    if len(values) < 2:
        return shown(median(values), pattern)
    return f"{pattern.format(median(values))} ({pattern.format(min(values))} to {pattern.format(max(values))})"


def note(value):
    """A recorded model or setup note, on one line and with no markup of its own."""
    return "unknown" if value is None else " ".join(str(value).split()).replace("<", "&lt;")


def differing(rows):
    """The parts of the setup that are not one and the same in all these rows."""
    return [k for k in SETUP if len(set().union(*(r[k] for r in rows))) > 1]


def render(results):
    lines = ["# Load test", "",
             "Eight small made-up changes, worked on by 1, 2 and 4 agents in a private test repository. "
             "This page is written from the saved results; do not edit it by hand.", ""]
    if not results:
        return "\n".join(lines + ["Not measured yet."]) + "\n"
    lines += ["Each number is the median over the runs of that row, followed by the lowest and highest when there are "
              "several; `-` means not known. Speed-up and token cost compare with one agent of the same version. "
              "Waiting to start is from the start of the run to the first commit or PR for a change. Waiting for CI is "
              "the time checks ran on the last commit of a PR, so it overlaps the wait for review. A run that has no "
              "end yet has no rate.", ""]
    head = ["Agents", "Runs", "Landed", "Changes per hour", "Speed-up", "Tokens per change", "Token cost",
            *(f"Minutes {s}" for s in STAGES)]
    previous = None
    for name, rows in versions(results):
        cols = head + (["Changes per hour, difference", "Tokens per change, difference"] if previous else [])
        lines += [f"## {name}", ""]
        if previous:
            lines += [f"Differences are against {previous[0][0].lower() + previous[0][1:]}.", ""]
        if differing(rows.values()):
            lines += [f"**Warning:** the runs of this version differ in {', '.join(differing(rows.values()))}, "
                      "so comparing its rows is not fair.", ""]
        for n in sorted(rows):
            old = previous[1].get(n) if previous else None
            if old and differing([rows[n], old]):
                lines += [f"**Warning:** with {n} agents, this and the previous version differ in "
                          f"{', '.join(differing([rows[n], old]))}, so the difference is not a fair comparison.", ""]
        lines += ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
        one = rows.get(1, {})
        for n in sorted(set(AGENTS) | set(rows)):
            s = rows.get(n)
            if not s:
                lines.append("| " + " | ".join([str(n), "not measured"] + ["-"] * (len(cols) - 2)) + " |")
                continue
            rate, tokens = median(s["rate"]), median(s["tokens"])
            cells = [str(n), str(s["runs"]), f"{s['landed']}/{s['planned']}", spread(s["rate"], "{:.2f}"),
                     shown(ratio(rate, median(one.get("rate", []))), "{:.2f}x"), spread(s["tokens"], "{:,.0f}"),
                     shown(ratio(tokens, median(one.get("tokens", []))), "{:.2f}x"), *(spread(v) for v in s["stages"])]
            if previous:
                old = previous[1].get(n, {})
                for key, value, pattern in (("rate", rate, "{:+.2f}"), ("tokens", tokens, "{:+,.0f}")):
                    before = median(old.get(key, []))
                    cells.append(shown(None if value is None or before is None else value - before, pattern))
            lines.append("| " + " | ".join(cells) + " |")
        lines.append("")
        for n in sorted(rows):
            lines.append(f"- {n} agents: " + "; ".join(
                f"{k} {', '.join(sorted(map(note, rows[n][k])))}" for k in SETUP))
        lines.append("")
        previous = (name, rows)
    return "\n".join(lines)


def count(text):
    n = int(text)
    if not 1 <= n <= len(CHANGES):
        raise argparse.ArgumentTypeError(f"1 to {len(CHANGES)}")
    return n


def matching(pattern):
    def value(text):
        if not pattern.fullmatch(text):
            raise argparse.ArgumentTypeError(f"not valid: {text!r}")
        return text
    return value


def main(argv=None, out=sys.stdout, forge=None, own=None):
    parser = argparse.ArgumentParser(prog="load_test.py", description=__doc__.split("\n")[0], allow_abbrev=False)
    sub = parser.add_subparsers(dest="command", required=True)
    commands = {name: sub.add_parser(name, allow_abbrev=False) for name in ("prepare", "measure", "page")}
    for name in ("prepare", "measure"):
        commands[name].add_argument("--repo", required=True, type=matching(REPO), help="the private test repository")
        commands[name].add_argument("--run", required=True, type=matching(RUN), help="name of the run")
    commands["prepare"].add_argument("--agents", required=True, type=count)
    commands["prepare"].add_argument("--dry-run", action="store_true")
    commands["prepare"].add_argument("--model", help="the model of the agents")
    commands["prepare"].add_argument("--reviewer", help="the model of the reviewer")
    commands["prepare"].add_argument("--setup", help="a note on the rest of the setup")
    commands["measure"].add_argument("--tokens", metavar="FILE", help='{"total": n} or {"per_agent": [n, ...]}')
    commands["page"].add_argument("--results", required=True, metavar="DIR")
    commands["page"].add_argument("--out", required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "page":
            text = render(load_results(args.results))
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
            return 0
        forge = forge or open_forge(args.repo, ci.token() or None, getattr(args, "dry_run", False))
        if args.command == "prepare":
            prepare(forge, args.run, args.agents, args.dry_run, out, own=own,
                    setup={k: getattr(args, k) for k in SETUP})
        else:
            tokens = None
            if args.tokens:
                with open(args.tokens, encoding="utf-8") as f:
                    tokens = json.load(f)
            print(json.dumps(measure(forge, args.run, tokens), indent=2), file=out)
    except Refused as e:
        ci.error(e)
        return 2
    except (OSError, ValueError, ForgeError, http.client.HTTPException) as e:
        ci.error(f"load test failed: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
