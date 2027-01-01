#!/usr/bin/env python3
"""Merge gate: the merge-time rules the check engine does not cover. Standard library only.

Run by the reusable workflow reusable-merge-gate.yml from the PINNED toolkit, with the config of the PR's BASE commit, never
the PR head, so a PR cannot change the rules that judge it. The workflow first runs the engine's own
`build.base-allowed` check (rules from the base checkout); this script adds:

  claude/* -> a QA base (default `main`; set with --qa-base, repeatable; the workflow takes it from `merge_gate.qa_bases` in the base config, a trunk project sets ["main"];
     only with --require-qa): independent QA. A comment on the PR must start with `### QA report` (one short role-tag line before it is fine)
     and carry `QA by: <thread> | <model>` and a verdict line `Overall: PASS` (the QA template) or `Verdict: PASS` (alias), every verdict line exactly PASS; the QA model must differ from the model
     on the `Built by: <thread> | <model>` line (PR body or a comment). It must have the per-criterion rows of `validate.qa-report` (same code,
     `gates.ac_errors`): one row, exactly PASS, with real evidence for every criterion of the linked issue's test plan and of its acceptance criteria (issue: branch number, else `Closes #N`),
     without either at least one row; no second row, no row for another criterion. The named issue and its comments must be readable (`issues: read`; a 404 fails too). Only the LATEST report counts; only comments whose author_association is OWNER, MEMBER or
     COLLABORATOR count, for reports and for `Built by:` comments alike (the PR body is the PR author's). The template
     placeholder `PASS | FAIL` does not pass. The report must also carry `Reviewed head: <sha>` (7+ hex characters) that is a prefix of the PR's current head, else it is stale: re-run QA. Limit: when every agent posts as the same GitHub login this proves a
     report exists and names another model, not who wrote it.
     With --config and `low_risk_paths` there (the BASE commit's file): a change of the low tier (`lib/qa_tier.py`) needs no
     report, but the latest trusted report, if one exists, must say PASS. Anything unreadable means a report is required.

Usage: python3 -m botvaerk_gate.merge_gate --pr N [--repo OWNER/NAME] [--require-qa | --no-require-qa] [--qa-base BASE ...] [--config PATH]
       python3 -m botvaerk_gate.merge_gate --export-trusted-root DIR [--config PATH] [--drop-key KEY ...]
         (writes DIR/.botvaerk/config.json for the check engine, without the keys the engine's loader does not know)
Env: GH_TOKEN, GH_REPO (used by gh).
Exit 0 = every applicable gate passes, 1 = a gate failed (or anything could not be read).
"""
import argparse
import base64
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse

from botvaerk_checks.config import Config
from botvaerk_checks.lib.gates import ac_errors, is_qa_report, linked_issue_number

from .gh_rest import ApiError, GhApi

VERDICT = re.compile(r"^[ \t>*\-]*\**(Overall|Verdict):\**[ \t]*(.*?)[ \t]*$", re.I | re.M)
QA_BY = re.compile(r"^[ \t>*\-]*\**QA by:\**[ \t]*(.+?)[ \t]*\|[ \t]*(.+?)[ \t]*$", re.I | re.M)
BUILT_BY = re.compile(r"^[ \t>*\-]*\**Built by:\**[ \t]*(.+?)[ \t]*\|[ \t]*(.+?)[ \t]*$", re.I | re.M)


KEY_RE = re.compile(r"[A-Za-z0-9_.-]+")
DEFAULT_QA_BASES = ("main",)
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
    reports = [c for c in comments if trusted(c) and is_qa_report(c.get("body"))]
    reports.sort(key=lambda c: (c.get("created_at") or "", c.get("id") or 0))
    return reports[-1] if reports else None


REVIEWED = re.compile(r"^[ \t>*\-]*\**Reviewed head:\**[ \t]*`?([^\s`]*)", re.I | re.M)
HEX_SHA = re.compile(r"[0-9a-f]{7,40}")
FULL_SHA = re.compile(r"[0-9a-f]{40}")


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


COMPARE_COMMIT_LIMIT = 250   # GitHub lists at most 250 commits and 300 files per compare; at the limit the list may be cut
COMPARE_FILE_LIMIT = 300


def _compare(api, spec):
    """(commits, files, status, base commit sha, merge-base commit sha) of `GET compare/<spec>`, all pages. Raises on a cut list."""
    repo = getattr(api, "repo", "") or "{repo}"
    commits, files, page, base_sha, merge_base = [], [], 1, None, None
    while True:
        d = api.get(f"/repos/{repo}/compare/{spec}?per_page=100&page={page}")
        c, f = d.get("commits"), d.get("files") or []
        if not isinstance(c, list) or not isinstance(f, list):
            raise ValueError("unexpected compare answer")
        if page == 1:
            base_sha = (d.get("base_commit") or {}).get("sha")
            merge_base = (d.get("merge_base_commit") or {}).get("sha")
        commits += c
        files += f
        if len(c) < 100 and len(f) < 100:
            break
        page += 1
        if page > 10:
            raise ValueError("compare too large")
    total = d.get("total_commits")
    if len(commits) >= COMPARE_COMMIT_LIMIT or len(files) >= COMPARE_FILE_LIMIT or (isinstance(total, int) and total > len(commits)):
        raise ValueError("compare list is truncated")
    return commits, files, d.get("status"), base_sha, merge_base


def _paths(files):
    """{filename: (status, previous_filename)} of a compare's files; every path a file touches (also a rename source) is a key."""
    out = {}
    for f in files:
        out[f["filename"]] = (f.get("status"), f.get("previous_filename"))
        if f.get("previous_filename"):
            out.setdefault(f["previous_filename"], ("renamed-from", None))
    return out


def _tree(api, commit_sha):
    """{path: (blob sha, mode, type)} of the whole tree of a commit. Raises when GitHub cut the list."""
    repo = getattr(api, "repo", "") or "{repo}"
    d = api.get(f"/repos/{repo}/git/trees/{commit_sha}?recursive=1")
    if d.get("truncated") or not isinstance(d.get("tree"), list):
        raise ValueError("tree list is truncated")
    return {e["path"]: (e.get("sha"), e.get("mode"), e.get("type")) for e in d["tree"]}


def _resolve_reviewed(api, pr_number, prefix):
    """The full sha of the one commit of PR `pr_number` whose sha starts with `prefix` (7-40 hex). Resolved only against the PR's
    own commit list, never as a ref or a short name the API would look up (a branch or tag of that name cannot shadow it).
    Raises when the PR has 250 or more commits (the API's cap), or when no commit or several commits match."""
    repo = getattr(api, "repo", "") or "{repo}"
    if not isinstance(pr_number, int) or isinstance(pr_number, bool) or pr_number <= 0:
        raise ValueError("no PR number to list the PR's commits")
    shas, page = [], 1
    while True:
        d = api.get(f"/repos/{repo}/pulls/{pr_number}/commits?per_page=100&page={page}")
        if not isinstance(d, list):
            raise ValueError("unexpected commit list")
        shas += [str((c or {}).get("sha") or "").lower() for c in d]
        if len(d) < 100:
            break
        page += 1
        if page > 3:
            raise ValueError("PR has too many commits")
    if len(shas) >= COMPARE_COMMIT_LIMIT:
        raise ValueError("PR commit list is truncated")
    hits = {x for x in shas if FULL_SHA.fullmatch(x) and x.startswith(prefix.lower())}
    if len(hits) != 1:
        raise ValueError(f"{prefix} matches {len(hits)} commits of the PR, not exactly one")
    return hits.pop()


MERGE_BLOB_LIMIT = 1_000_000            # bytes per version of a file that is merged again here
MERGEABLE_MODES = ("100644", "100755")  # regular files only: no symlink or submodule


def _blob(api, sha):
    """The bytes of blob `sha`. Raises unless they are complete (they hash back to `sha`), text and within the size limit."""
    repo = getattr(api, "repo", "") or "{repo}"
    d = api.get(f"/repos/{repo}/git/blobs/{sha}")
    if d.get("encoding") != "base64":
        raise ValueError("unexpected blob answer")
    data = base64.b64decode(d["content"])
    if _blob_sha(data) != sha:
        raise ValueError("blob content does not match its sha")
    if len(data) > MERGE_BLOB_LIMIT or b"\0" in data:
        raise ValueError("binary or too large to merge")
    return data


def _blob_sha(data):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _merge_file(ours, old, theirs):
    """`git merge-file` of the three byte strings; raises on a conflict or any other non-zero exit. Runs in an empty
    temporary directory without system or user git config; no checkout, and nothing of the PR is executed."""
    with tempfile.TemporaryDirectory() as d:
        for name, data in (("ours", ours), ("old", old), ("theirs", theirs)):
            with open(os.path.join(d, name), "wb") as f:
                f.write(data)
        env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": d, "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CEILING_DIRECTORIES": os.path.dirname(d)}
        r = subprocess.run(["git", "merge-file", "-p", "-q", "ours", "old", "theirs"], cwd=d, env=env,
                           capture_output=True, timeout=30)
    if r.returncode != 0:
        raise ValueError("the two sides conflict")
    return r.stdout


def clean_merge_entry(api, old, reviewed, new):
    """The (blob sha, mode, type) a clean three-way merge gives for a file that both sides have: `old` at the old merge-base,
    `reviewed` at the reviewed commit, `new` at the new merge-base. Raises when there is none: added, removed or renamed on
    a side, not a regular file, binary, or a content or mode conflict."""
    if not all(e and e[2] == "blob" and e[1] in MERGEABLE_MODES for e in (old, reviewed, new)):
        raise ValueError("added, removed or not a regular file on one side")
    pick = []
    for o, r, n in zip(old[:2], reviewed[:2], new[:2]):
        pick.append(r if n in (o, r) else n if r == o else None)
    sha, mode = pick
    if mode is None:
        raise ValueError("the file mode conflicts")
    if sha is None:   # both sides changed the content differently
        sha = _blob_sha(_merge_file(_blob(api, reviewed[0]), _blob(api, old[0]), _blob(api, new[0])))
    return sha, mode, "blob"


def base_merge_only(api, base, reviewed, head, pr_number=None):
    """None when every commit after `reviewed` that is not on `base` is a merge whose second parent is on `base` and those merges
    added nothing to the PR's own files beyond what the base had; else the reason. Any API problem is a reason (closed).
    That means: same paths and statuses against the base, and for each such path the blob and mode at `head` are those at
    `reviewed` when the base left the path alone (same at the old and the new merge-base). When the base changed it too, they are
    exactly the clean three-way merge of old merge-base, `reviewed` and new merge-base (`clean_merge_entry`), so a hand edit, a
    conflict resolution or a thrown-away base change is refused.
    `reviewed` (a 7-40 hex prefix) is resolved only against the PR's own commits to a full sha, used everywhere after that.
    `base` is resolved once to a commit sha (`git/ref/heads/<base>`, so a tag of the same name cannot shadow it) and that sha is
    used in every compare. REST only, so no checkout of the PR is needed."""
    try:
        repo = getattr(api, "repo", "") or "{repo}"
        reviewed_full = _resolve_reviewed(api, pr_number, reviewed)
        if not FULL_SHA.fullmatch(head or ""):
            return "could not resolve the head to a commit"
        ref = api.get(f"/repos/{repo}/git/ref/heads/{urllib.parse.quote(base, safe='/')}")
        base_sha = (ref.get("object") or {}).get("sha") or ""
        if ref.get("object", {}).get("type", "commit") != "commit" or not FULL_SHA.fullmatch(base_sha):
            return f"could not resolve {base} to a commit"
        after, _, status, _, _ = _compare(api, f"{reviewed_full}...{head}")
        if status != "ahead":
            return f"reviewed commit {reviewed[:7]} is not an ancestor of the head"
        on_pr_head, files_head, _, _, mb_head = _compare(api, f"{base_sha}...{head}")
        _, files_rev, _, _, mb_rev = _compare(api, f"{base_sha}...{reviewed_full}")
        if not (mb_head and mb_rev and FULL_SHA.fullmatch(mb_head) and FULL_SHA.fullmatch(mb_rev)):
            return "could not resolve the merge-base of the base and the PR"
        own = {c["sha"] for c in on_pr_head}
        for c in after:
            if c["sha"] not in own:
                continue   # already on the base branch (brought in by a base merge)
            parents = [p["sha"] for p in c.get("parents") or []]
            if len(parents) != 2:
                return f"{c['sha'][:7]} after the reviewed commit is not a merge of {base}"
            if parents[1] in own:
                return f"merge {c['sha'][:7]} merges something that is not on {base}"
        p_rev, p_head = _paths(files_rev), _paths(files_head)
        if p_rev != p_head:
            return "a merge after the reviewed commit changed which files the PR touches"
        t_rev, t_head = _tree(api, reviewed_full), _tree(api, head)
        m_old = m_new = {}
        if mb_rev != mb_head:   # the base moved
            m_old, m_new = _tree(api, mb_rev), _tree(api, mb_head)
        forward = False
        for path in sorted(p_head):
            status = p_head[path][0]
            if status == "removed" and (path in t_rev or path in t_head):
                return f"{path} is removed by the PR but present again"
            if m_old.get(path) == m_new.get(path):
                if t_rev.get(path) != t_head.get(path):
                    return f"a merge after the reviewed commit changed the content or mode of {path}"
                continue
            refused = f"base changed {path} since QA: re-run QA"
            if status != "modified":
                return refused
            try:
                if not forward:   # merging is only meaningful when the new merge-base descends from the old one
                    if _compare(api, f"{mb_rev}...{mb_head}")[2] != "ahead":
                        raise ValueError("the new merge-base does not descend from the one QA saw")
                    forward = True
                expected = clean_merge_entry(api, m_old.get(path), t_rev.get(path), m_new.get(path))
            except Exception as e:   # closed on anything
                return f"{refused}; no clean merge to compare with: {e}"
            if t_head.get(path) != expected:
                return f"{refused}; the head is not the clean merge of the reviewed file and {base}'s"
    except Exception as e:   # closed on anything, including another client's error class
        return f"could not compare the reviewed commit with the head ({e})"
    return None


def linked_issue(head_ref, pr_body, get_issue, list_comments):
    """(issue, its comments) of the PR's linked issue for `check_qa`; (None, []) when the PR names none. Any read error is
    raised, 404 too (GitHub also answers 404 for what a token may not see): the caller fails closed."""
    n = linked_issue_number(head_ref, pr_body)
    if n is None:
        return None, []
    return get_issue(n), list_comments(n)


def unreadable_issue(e):
    return (f"cannot read the linked issue and its comments, where the test plan is ({e}): give the job 'issues: read', "
            "check that the branch number or 'Closes #N' names a real issue, and re-run; failing closed")


def verdict_problems(body):
    """[problem] unless the report's verdict lines are there and all exactly PASS."""
    found = [(k.capitalize(), v.strip()) for k, v in VERDICT.findall(body)]
    values = {re.sub(r"[*`_\s]+", " ", v).strip().upper() for _, v in found}
    if not found:
        return ["the latest QA report has no 'Overall: PASS' (template) or 'Verdict: PASS' line"]
    if values != {"PASS"}:
        shown = "; ".join(f"'{k}: {v}'" for k, v in found)
        return [f"the latest QA report says {shown}: every 'Overall:'/'Verdict:' line must be exactly PASS "
                "(the template line 'PASS | FAIL' does not count, and two lines must not disagree)"]
    return []


def low_risk_problem(api, pr_number, low, params, entries, head_sha):
    """None when PR `pr_number` at `head_sha` is a low-risk change, else why not. The changed paths are the difference of
    the git trees of the merge base and the head, so there is no file-list cap, a rename shows both names, and a symlink,
    submodule, executable file or mode change is seen. Any API problem or cut tree is a reason (closed)."""
    from botvaerk_checks.lib import qa_tier   # lazy: qa_tier's imports are not needed by the other gates
    try:
        repo = getattr(api, "repo", "") or "{repo}"
        pr = api.get(f"/repos/{repo}/pulls/{pr_number}")
        if not FULL_SHA.fullmatch(head_sha or "") or pr["head"]["sha"] != head_sha:
            return "the PR head is not the commit being judged"
        d = api.get(f"/repos/{repo}/compare/{pr['base']['sha']}...{head_sha}?per_page=1")
        old, new = ({p: e for p, e in _tree(api, sha).items() if e[2] != "tree"}
                    for sha in (d["merge_base_commit"]["sha"], head_sha))
        changed = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p))
        for path in changed:
            if any(e[1:] != ("100644", "blob") for e in (old.get(path), new.get(path)) if e):
                return f"{path!r} is not a plain file (symlink, submodule, executable or mode change)"
        return qa_tier.path_problem(changed, low, params, entries)
    except Exception as e:   # closed on anything
        return f"the change cannot be read ({e})"


def low_level(api, pr_number, config_path, head_sha):
    """(is low, line to print) by the rules of `config_path` (the BASE commit's config); (False, None) without
    low_risk_paths, so nothing changes for such a project."""
    try:
        config = Config.load(config_path)
        if not config.low_risk_paths:
            return False, None
        why = low_risk_problem(api, pr_number, config.low_risk_paths, config.params("validate.qa-tier"),
                               config.protected_paths, head_sha)
    except Exception as e:   # closed on anything
        why = f"cannot read {config_path}: {e}"
    if why is None:
        return True, "QA level: low (every changed file is on low_risk_paths, none risky or protected): no QA report required"
    return False, f"QA level: not low ({why}): QA report required"


def check_qa(pr_body, comments, head_sha=None, api=None, base=None, pr_number=None, issue=None, issue_comments=()):
    """[problem] for the independent QA stopgap; [] = pass.

    The report needs the per-criterion rows of `gates.ac_errors`; `issue` and `issue_comments` (from `linked_issue`) give
    the test plan, read from the issue body, then trusted PR comments, then trusted issue comments.
    With `head_sha` (the PR's current head, passed by the merge gate and the merge bot) the latest report must also carry
    `Reviewed head: <sha>` that is a prefix (7+ hex characters) of it, so a push after QA needs a new QA.
    Without it (offline lint of a report file) that one rule is skipped.
    With `api`, `base` and `pr_number` a stale `Reviewed head:` is still accepted when only merges of `base` came after it and they added
    nothing to the PR's own files beyond the base's changes (`base_merge_only`); any other difference, or an API error, keeps the
    "re-run QA" reason."""
    rep = latest_qa_report(comments)
    if rep is None:
        return ["no PR comment starting '### QA report' (one short role-tag line like '🔍 QA' may come first; post the QA report from the separate QA thread)"]
    body = rep.get("body") or ""
    errs = verdict_problems(body)
    plan_comments = [c for c in list(comments) + list(issue_comments) if trusted(c)]
    errs += [f"the latest {e}" for e in ac_errors(issue, plan_comments, body)]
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
        seen = reviewed_sha(body)
        if problem and seen and api is not None and base:   # a well-formed but stale sha
            why = base_merge_only(api, base, seen, head_sha.strip().lower(), pr_number)
            if why is None:
                problem = None
            else:
                problem += f" ({why})"
        if problem:
            errs.append(problem)
    return errs


def reviewed_format_problem(body):
    """Format-only `Reviewed head:` finding for the offline lint (no head available), else None."""
    return stale_problem(body, None)


def needs_qa(head, base, require_qa=True, qa_bases=DEFAULT_QA_BASES):
    if isinstance(qa_bases, str):
        qa_bases = (qa_bases,)
    return require_qa and fnmatch.fnmatchcase(head, "claude/*") and base in qa_bases


def evaluate(head, base, pr_body, comments, require_qa=True, qa_bases=DEFAULT_QA_BASES, head_sha=None, api=None, pr_number=None, low=False):
    """[(gate, [problems])]. Only gates that apply to this head/base pair are listed. `low`: see low_level."""
    gates = []
    if low and needs_qa(head, base, require_qa, qa_bases):
        rep = latest_qa_report(comments)
        gates.append(("independent-qa", [] if rep is None else verdict_problems(rep.get("body") or "")))
    elif needs_qa(head, base, require_qa, qa_bases):
        issue, issue_comments, unread = None, [], []
        if api is not None:
            try:
                issue, issue_comments = linked_issue(head, pr_body, lambda n: api.get(f"repos/{{repo}}/issues/{n}"),
                                                     lambda n: api.paged(f"repos/{{repo}}/issues/{n}/comments"))
            except Exception as e:   # closed on anything
                unread = [unreadable_issue(e)]
        gates.append(("independent-qa", unread + check_qa(pr_body, comments, head_sha, api, base, pr_number,
                                                          issue, issue_comments)))
    return gates


def render(gates):
    if not gates:
        return ["PASS: no merge-gate rule applies to this head/base pair (base-allowed is checked by its own step)."]
    out = []
    for name, errs in gates:
        out.append(f"[{'FAIL' if errs else 'PASS'}] {name}")
        out += [f"    - {e}" for e in errs]
    return out


def run(api, pr_number, out=print, require_qa=True, qa_bases=DEFAULT_QA_BASES, config_path=None):
    """Returns the exit code. Any read problem is a FAIL (closed)."""
    try:
        pr = api.get(f"repos/{{repo}}/pulls/{pr_number}")
        head, base, head_sha = pr["head"]["ref"], pr["base"]["ref"], pr["head"]["sha"]
        body = pr.get("body") or ""
        comments = api.paged(f"repos/{{repo}}/issues/{pr_number}/comments")
    except (ApiError, KeyError, TypeError) as e:
        out(f"FAILED: could not read PR #{pr_number} ({e}); failing closed")
        return 1
    low, level = (low_level(api, pr_number, config_path, head_sha)
                  if config_path and needs_qa(head, base, require_qa, qa_bases) else (False, None))
    gates = evaluate(head, base, body, comments, require_qa, qa_bases, head_sha, api, pr_number, low)
    lines = [f"PR #{pr_number}: {head} -> {base}"] + ([level] if level else []) + render(gates)
    out("\n".join(lines))
    return 1 if any(errs for _, errs in gates) else 0


def main(argv=None, api=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--pr", type=int)
    p.add_argument("--repo", default="")
    p.add_argument("--require-qa", action=argparse.BooleanOptionalAction, default=True,
                   help="independent QA report for claude/* -> a QA base (default on)")
    p.add_argument("--qa-base", action="append", default=None, metavar="BASE",
                   help="base branch that needs the QA report; repeatable (default: main)")
    p.add_argument("--export-trusted-root", metavar="DIR")
    p.add_argument("--config", help="the BASE commit's config.json: for low_risk_paths, and the source of --export-trusted-root "
                                    "(default there: .botvaerk/config.json)")
    p.add_argument("--drop-key", action="append", default=[], help="with --export-trusted-root; repeatable")
    a = p.parse_args(argv)
    if a.export_trusted_root:
        bad = [k for k in a.drop_key if not KEY_RE.fullmatch(k)]
        if bad:
            print(f"bad --drop-key {bad}", file=sys.stderr)
            return 2
        try:
            export_trusted_root(a.config or ".botvaerk/config.json", a.export_trusted_root, a.drop_key)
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
    code = run(api, a.pr, out, a.require_qa, qa_bases, a.config)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("## Merge gate\n\n```\n" + "\n".join(lines) + "\n```\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
