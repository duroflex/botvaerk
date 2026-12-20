#!/usr/bin/env python3
"""Merge gate: the merge-time rules the check engine does not cover. Standard library only.

Run by the reusable workflow merge-gate.yml from the PINNED toolkit, with the config of the PR's BASE commit, never
the PR head, so a PR cannot change the rules that judge it. The workflow first runs the engine's own
`build.base-allowed` check (rules from the base checkout); this script adds:

  claude/* -> a QA base (default `next`; set with --qa-base, repeatable; the workflow takes it from `merge_gate.qa_bases` in the base config, a trunk project sets ["main"];
     only with --require-qa): independent QA. A comment on the PR must start with `### QA report`
     and carry `QA by: <thread> | <model>` and a verdict line `Overall: PASS` (the QA template) or `Verdict: PASS` (alias), every verdict line exactly PASS; the QA model must differ from the model
     on the `Built by: <thread> | <model>` line (PR body or a comment). Only the LATEST report counts; only comments whose author_association is OWNER, MEMBER or
     COLLABORATOR count, for reports and for `Built by:` comments alike (the PR body is the PR author's). The template
     placeholder `PASS | FAIL` does not pass. The report must also carry `Reviewed head: <sha>` (7+ hex characters) that is a prefix of the PR's current head, else it is stale: re-run QA. Limit: when every agent posts as the same GitHub login this proves a
     report exists and names another model, not who wrote it.

Usage: python3 -m botvaerk_gate.merge_gate --pr N [--repo OWNER/NAME] [--require-qa | --no-require-qa] [--qa-base BASE ...]
       python3 -m botvaerk_gate.merge_gate --export-trusted-root DIR [--config PATH] [--drop-key KEY ...]
         (writes DIR/.botvaerk/config.json for the check engine, without the keys the engine's loader does not know)
Env: GH_TOKEN, GH_REPO (used by gh).
Exit 0 = every applicable gate passes, 1 = a gate failed (or anything could not be read).
"""
import argparse
import fnmatch
import json
import os
import re
import sys

from .gh_rest import ApiError, GhApi

QA_HEAD = "### qa report"
VERDICT = re.compile(r"^[ \t>*\-]*\**(Overall|Verdict):\**[ \t]*(.*?)[ \t]*$", re.I | re.M)
QA_BY = re.compile(r"^[ \t>*\-]*\**QA by:\**[ \t]*(.+?)[ \t]*\|[ \t]*(.+?)[ \t]*$", re.I | re.M)
BUILT_BY = re.compile(r"^[ \t>*\-]*\**Built by:\**[ \t]*(.+?)[ \t]*\|[ \t]*(.+?)[ \t]*$", re.I | re.M)


KEY_RE = re.compile(r"[A-Za-z0-9_.-]+")
DEFAULT_QA_BASES = ("next",)
# a safe branch name: no leading '-' or '.', no '..', only letters, digits and _ . / -
BASE_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]*")


def valid_base(name):
    name = name or ""
    return (bool(BASE_RE.fullmatch(name)) and ".." not in name and "//" not in name and "/." not in name
            and not name.endswith(("/", ".", ".lock")) and ".lock/" not in name)


def export_trusted_root(config_path, dest, drop_keys=()):
    """Copy .botvaerk/config.json (read from the BASE checkout) to dest/.botvaerk/config.json without `drop_keys`
    (project-only keys that the engine's strict config loader rejects), so `botvaerk_checks --trusted-root dest` can
    load it. Raises ValueError/OSError on anything unreadable, including a missing file (fail closed: the rules must
    exist on the base branch)."""
    with open(config_path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{config_path} must be a JSON object")
    # `merge_gate` is read by the workflow itself (qa_bases), never by the engine
    data = {k: v for k, v in data.items() if k not in set(drop_keys) | {"merge_gate"}}
    os.makedirs(os.path.join(dest, ".botvaerk"), exist_ok=True)
    with open(os.path.join(dest, ".botvaerk", "config.json"), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    return data


def norm_name(s):
    """Lowercase, drop a leading 'claude', keep letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^claude[\W_]*", "", (s or "").strip().lower()))


def same_model(a, b):
    a, b = norm_name(a), norm_name(b)
    return a == b or bool(a and b and (a in b or b in a))


def placeholder(s):
    s = (s or "").strip()
    return not re.search(r"[A-Za-z0-9]", s) or (s.startswith("<") and s.endswith(">"))


TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")


def trusted(comment):
    """Only repo insiders count: anyone can comment on a public PR, a stranger's report must not decide the gate."""
    return isinstance(comment, dict) and comment.get("author_association") in TRUSTED


def latest_qa_report(comments):
    reports = [c for c in comments if trusted(c) and (c.get("body") or "").lstrip().lower().startswith(QA_HEAD)]
    reports.sort(key=lambda c: (c.get("created_at") or "", c.get("id") or 0))
    return reports[-1] if reports else None


REVIEWED = re.compile(r"^[ \t>*\-]*\**Reviewed head:\**[ \t]*`?([^\s`]*)", re.I | re.M)
HEX_SHA = re.compile(r"[0-9a-f]{7,40}")


def strip_fences(text):
    """Drop fenced code blocks (an unclosed fence runs to the end), so a quoted example `Built by:` line never counts.
    Same rule as `strip_fences` in botvaerk_checks/lib/gates.py; copied because this module stays standard-library only."""
    out, fence = [], None
    for line in (text or "").splitlines():
        m = re.match(r"^\s*(`{3,}|~{3,})", line)
        if fence is None:
            if m:
                fence = m.group(1)
            else:
                out.append(line)
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line.strip()[len(m.group(1)):].strip():
            fence = None
    return "\n".join(out)


def find_built(pr_body, comments, rep):
    """The first real `Built by:` match: the PR body, then trusted comments other than the report `rep` (never the report itself)."""
    for text in [pr_body or ""] + [c.get("body") or "" for c in comments if c is not rep and trusted(c)]:
        m = BUILT_BY.search(strip_fences(text))
        if m and not placeholder(m.group(1)) and not placeholder(m.group(2)):
            return m
    return None


def find_all_built(pr_body, comments, rep):
    """Every real `Built by:` match (regex matches, deduplicated by thread and model): the PR body, then trusted comments other
    than the report `rep` (never the report itself). Several lines in one text all count; lines inside fenced code blocks do not."""
    out, seen = [], set()
    for text in [pr_body or ""] + [c.get("body") or "" for c in comments if c is not rep and trusted(c)]:
        for m in BUILT_BY.finditer(strip_fences(text)):
            key = (m.group(1).strip(), m.group(2).strip())
            if not placeholder(key[0]) and not placeholder(key[1]) and key not in seen:
                seen.add(key)
                out.append(m)
    return out


def reviewed_sha(body):
    """The report's `Reviewed head:` value (lowercase) when it is 7-40 hex characters, else None. The one parser the gate, lint and release report share."""
    m = REVIEWED.search(body or "")
    seen = (m.group(1) if m else "").strip().lower()
    return seen if HEX_SHA.fullmatch(seen) else None


def stale_problem(body, head_sha):
    """Reason when the report's `Reviewed head:` is not a prefix (7+ hex) of `head_sha`, else None.
    With `head_sha=None` only the format is checked (offline lint)."""
    m = REVIEWED.search(body or "")
    seen = (m.group(1) if m else "").strip().lower()
    head = (head_sha or "").strip().lower()
    if not seen:
        return "the latest QA report has no 'Reviewed head: <sha>' line" + (f", PR head is {head[:7]}" if head else "") + ": re-run QA"
    if not HEX_SHA.fullmatch(seen):
        return f"the latest QA report's 'Reviewed head: {seen[:40]}' is not a commit sha of 7 or more hex characters: re-run QA"
    if head_sha is None:
        return None
    if not head.startswith(seen):
        return f"QA report reviewed {seen[:7]}, PR head is {head[:7]}: re-run QA"
    return None


def check_qa(pr_body, comments, head_sha=None):
    """[problem] for the independent QA stopgap; [] = pass.

    With `head_sha` (the PR's current head, passed by the merge gate and the merge bot) the latest report must also carry
    `Reviewed head: <sha>` that is a prefix (7+ hex characters) of it, so a push after QA needs a new QA.
    Without it (offline lint of a report file) that one rule is skipped."""
    rep = latest_qa_report(comments)
    if rep is None:
        return ["no PR comment starting '### QA report' (post the QA report from the separate QA thread)"]
    body = rep.get("body") or ""
    errs = []
    found = [(k.capitalize(), v.strip()) for k, v in VERDICT.findall(body)]
    values = {re.sub(r"[*`_\s]+", " ", v).strip().upper() for _, v in found}
    if not found:
        errs.append("the latest QA report has no 'Overall: PASS' (template) or 'Verdict: PASS' line")
    elif values != {"PASS"}:
        shown = "; ".join(f"'{k}: {v}'" for k, v in found)
        errs.append(f"the latest QA report says {shown}: every 'Overall:'/'Verdict:' line must be exactly PASS "
                    "(the template line 'PASS | FAIL' does not count, and two lines must not disagree)")
    qa = QA_BY.search(body)
    if not qa or placeholder(qa.group(1)) or placeholder(qa.group(2)):
        errs.append("the latest QA report has no real 'QA by: <thread> | <model>' line")
        return errs
    built = find_all_built(pr_body, comments, rep)
    if not built:
        errs.append("no 'Built by: <thread> | <model>' line in the PR body or another PR comment, "
                    "so QA independence cannot be checked")
    else:
        for b in built:
            if same_model(qa.group(2), b.group(2)):
                errs.append(f"QA model '{qa.group(2)}' is the build model '{b.group(2)}': QA must run on another model")
    if head_sha is not None:
        problem = stale_problem(body, head_sha)
        if problem:
            errs.append(problem)
    return errs


def reviewed_format_problem(body):
    """Format-only `Reviewed head:` finding for the offline lint (no head available), else None."""
    return stale_problem(body, None)


def evaluate(head, base, pr_body, comments, require_qa=True, qa_bases=DEFAULT_QA_BASES, head_sha=None):
    """[(gate, [problems])]. Only gates that apply to this head/base pair are listed."""
    gates = []
    if isinstance(qa_bases, str):
        qa_bases = (qa_bases,)
    if require_qa and fnmatch.fnmatchcase(head, "claude/*") and base in qa_bases:
        gates.append(("independent-qa", check_qa(pr_body, comments, head_sha)))
    return gates


def render(gates):
    if not gates:
        return ["PASS: no merge-gate rule applies to this head/base pair (base-allowed is checked by its own step)."]
    out = []
    for name, errs in gates:
        out.append(f"[{'FAIL' if errs else 'PASS'}] {name}")
        out += [f"    - {e}" for e in errs]
    return out


def run(api, pr_number, out=print, require_qa=True, qa_bases=DEFAULT_QA_BASES):
    """Returns the exit code. Any read problem is a FAIL (closed)."""
    try:
        pr = api.get(f"repos/{{repo}}/pulls/{pr_number}")
        head, base, head_sha = pr["head"]["ref"], pr["base"]["ref"], pr["head"]["sha"]
        body = pr.get("body") or ""
        comments = api.paged(f"repos/{{repo}}/issues/{pr_number}/comments")
    except (ApiError, KeyError, TypeError) as e:
        out(f"FAILED: could not read PR #{pr_number} ({e}); failing closed")
        return 1
    gates = evaluate(head, base, body, comments, require_qa, qa_bases, head_sha)
    lines = [f"PR #{pr_number}: {head} -> {base}"] + render(gates)
    out("\n".join(lines))
    return 1 if any(errs for _, errs in gates) else 0


def main(argv=None, api=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pr", type=int)
    p.add_argument("--repo", default="")
    p.add_argument("--require-qa", action=argparse.BooleanOptionalAction, default=True,
                   help="independent QA report for claude/* -> a QA base (default on)")
    p.add_argument("--qa-base", action="append", default=None, metavar="BASE",
                   help="base branch that needs the QA report; repeatable (default: next; trunk projects: main)")
    p.add_argument("--export-trusted-root", metavar="DIR")
    p.add_argument("--config", default=".botvaerk/config.json", help="with --export-trusted-root")
    p.add_argument("--drop-key", action="append", default=[], help="with --export-trusted-root; repeatable")
    a = p.parse_args(argv)
    if a.export_trusted_root:
        bad = [k for k in a.drop_key if not KEY_RE.fullmatch(k)]
        if bad:
            print(f"bad --drop-key {bad}", file=sys.stderr)
            return 2
        try:
            export_trusted_root(a.config, a.export_trusted_root, a.drop_key)
        except (OSError, ValueError) as e:
            print(f"FAILED: cannot export the trusted config ({e}); failing closed. The rules are read from the "
                  "BASE commit: .botvaerk/config.json must exist there",
                  file=sys.stderr)
            return 1
        print(f"wrote {a.export_trusted_root}/.botvaerk/config.json")
        return 0
    if not a.pr:
        p.error("--pr is required")
    qa_bases = tuple(a.qa_base) if a.qa_base else DEFAULT_QA_BASES
    bad = [b for b in qa_bases if not valid_base(b)]
    if bad:
        print(f"bad --qa-base {bad}", file=sys.stderr)
        return 2
    api = api or GhApi(a.repo or None)
    lines = []

    def out(s):
        lines.append(s)
        print(s)
    code = run(api, a.pr, out, a.require_qa, qa_bases)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## Merge gate\n\n```\n" + "\n".join(lines) + "\n```\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
