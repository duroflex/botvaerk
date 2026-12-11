#!/usr/bin/env python3
"""Publish the release candidate. Standard library only.

Called by the reusable workflow rc-build.yml after the parts ran. It
  1. writes a summary report (commits and PRs in rc/<date> since main, every part's result, and a plain
     "SKIPPED: <why>" for each optional part whose entry point does not exist: never a fake pass),
  2. creates or updates the GitHub pre-release `rc-<date>` as a DRAFT and uploads that report (+ the files the parts
     produced) (an immutable release takes no upload once published; if `rc-<date>` is already published and
     immutable the tag `rc-<date>.<n>` is used),
  3. opens or refreshes the `rc/<date> -> main` PR for the owner, linking the pre-release, labelled `rc`,
  4. publishes the release (draft:false) LAST; when an upload failed it stays a draft.
It publishes even when a part is red (the owner sees it) and then exits 1.

A PART is one command of the build job, described in a JSON list (--parts FILE):
  {"name": "tests", "label": "Unit tests", "required": true, "command": "make test",
   "asset_glob": "*.md", "if_exists": "scripts/x.py"}
name (required, [a-z0-9_-]), label, required (default false), command (required; run by the rc-build.yml build job, never by this
script), asset_glob (files the part must leave in its output folder; a part that said success but left none is graded
FAIL), if_exists (path; absent = the part is SKIPPED).
With --run-id the conclusion of each part's build job is read from the Actions API and wins over the files (the rc commit's
code wrote those, so it could forge them); without it only the files count (local runs).
Results come from --parts-dir (one folder `rc-part-<name>/` per part: file `outcome` and folder `files/`, as the
workflow's artifacts lay them out) and from --result NAME=OUTCOME (extra results such as a caller's reusable-workflow
jobs; always required). OUTCOME is a GitHub step/job result: success | failure | cancelled | skipped.

Usage: python3 -m botvaerk_rc.rc_publish --ref rc/2026-12-10 --sha <sha> --run-url <url> [--run-id N]
         [--parts FILE --parts-dir DIR] [--result NAME=OUTCOME ...] [--asset PATH ...]
         [--out-dir DIR] [--attribution-login LOGIN] [--pr-label rc]
Env: GH_TOKEN, GH_REPO (used by gh).
"""
import argparse
import datetime
import fnmatch
import json
import os
import re
import subprocess
import sys

from .gh_rest import ApiError, GhApi

REF_RE = re.compile(r"rc/(\d{4}-\d{2}-\d{2})")   # used with fullmatch
NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")   # fullmatch
LOGIN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}(\[bot\])?")   # fullmatch
OUTCOMES = ("success", "failure", "cancelled", "skipped")
MAX_COMMITS = 100


def parse_ref(ref):
    """rc/<yyyy-mm-dd> -> the date, only for a whole-string match of a REAL calendar date, else None."""
    m = REF_RE.fullmatch(ref) if isinstance(ref, str) else None
    if not m:
        return None
    try:
        datetime.date.fromisoformat(m.group(1))
    except ValueError:
        return None
    return m.group(1)


def parse_parts(text):
    """JSON list of part specs -> normalised list. ValueError on anything malformed (fail closed)."""
    try:
        data = json.loads(text) if text and text.strip() else []
    except ValueError as e:
        raise ValueError(f"parts is not valid JSON: {e}") from None
    if not isinstance(data, list):
        raise ValueError("parts must be a JSON list")
    out, seen = [], set()
    for p in data:
        if not isinstance(p, dict) or not isinstance(p.get("name"), str) or not NAME_RE.fullmatch(p["name"]):
            raise ValueError(f"every part needs a name matching {NAME_RE.pattern}: {p!r}")
        if p["name"] in seen:
            raise ValueError(f"duplicate part name '{p['name']}'")
        seen.add(p["name"])
        for k in ("label", "asset_glob", "if_exists", "command"):
            if k in p and not isinstance(p[k], str):
                raise ValueError(f"part '{p['name']}': {k} must be a string")
        if not isinstance(p.get("command"), str) or not p["command"].strip():
            raise ValueError(f"part '{p['name']}': command is required (a bash command)")
        if "required" in p and not isinstance(p["required"], bool):
            raise ValueError(f"part '{p['name']}': required must be true or false")
        glob = p.get("asset_glob", "")
        if "/" in glob or glob == "..":
            raise ValueError(f"part '{p['name']}': asset_glob must match a file name, not a path")
        out.append({"name": p["name"], "label": (p.get("label") or p["name"]).strip()[:80] or p["name"],
                    "required": bool(p.get("required", False)), "asset_glob": glob,
                    "if_exists": p.get("if_exists", ""), "command": p["command"]})
    return out


def parse_results(pairs):
    out = {}
    for p in pairs or []:
        name, _, outcome = p.partition("=")
        if not NAME_RE.fullmatch(name) or outcome not in OUTCOMES:
            raise ValueError(f"bad --result '{p}'")
        out[name] = outcome
    return out


def _regular(path):
    return os.path.isfile(path) and not os.path.islink(path)


def load_parts_dir(parts, parts_dir):
    """(results, assets, refused) from the artifact layout `<dir>/rc-part-<name>/{outcome,files/*}`.
    assets is [(part name, path)]. A missing or odd outcome file is simply no result (graded FAIL later)."""
    results, assets, refused = {}, [], []
    for p in parts:
        base = os.path.join(parts_dir, f"rc-part-{p['name']}")
        out_file = os.path.join(base, "outcome")
        if _regular(out_file):
            with open(out_file, encoding="utf-8") as f:
                value = f.read(64).strip()
            if value in OUTCOMES:
                results[p["name"]] = value
        files = os.path.join(base, "files")
        if os.path.isdir(files) and not os.path.islink(files):
            for n in sorted(os.listdir(files)):
                path = os.path.join(files, n)
                if not _regular(path) or not fnmatch.fnmatchcase(n, p["asset_glob"] or "*"):
                    refused.append(path)   # a symlink, a folder, or a name the part's asset_glob does not allow
                else:
                    assets.append((p["name"], path))
    return results, assets, refused


JOB_CONCLUSIONS = {"success": "success", "failure": "failure", "timed_out": "failure", "startup_failure": "failure",
                   "action_required": "failure", "neutral": "failure", "stale": "failure",
                   "cancelled": "cancelled", "skipped": "skipped"}


def job_results(api, run_id, parts):
    """{part name: success|failure|cancelled|skipped} read from the Actions API (the conclusion of the part's build job).
    The rc commit's code cannot write these: they come from the platform, not from the artifact. A job is the one named
    `part <name>` (or `<caller job> / part <name>` when the workflow is called by another one). A part with no such job,
    or one with no conclusion yet, is simply absent (graded FAIL later)."""
    jobs = api.paged(f"repos/{{repo}}/actions/runs/{int(run_id)}/jobs?filter=latest", key="jobs")
    out = {}
    for p in parts:
        want = f"part {p['name']}"
        found = [j for j in jobs if isinstance(j, dict) and (j.get("name") == want or str(j.get("name", "")).endswith(f" / {want}"))]
        if len(found) == 1 and found[0].get("conclusion") in JOB_CONCLUSIONS:
            out[p["name"]] = JOB_CONCLUSIONS[found[0]["conclusion"]]
    return out


def reconcile(parts, file_results, jobs):
    """The platform's job conclusion wins over the artifact's outcome file (which the rc code could forge).
    Job not success (failure, cancelled, skipped, or not found) -> that, never the file. Job success -> the file's word,
    but `skipped` only for a part that declares if_exists (a part that always runs cannot quietly skip). The files can
    only make a result worse, never better than the job says."""
    out = {k: v for k, v in file_results.items() if k not in {p["name"] for p in parts}}   # extra results stay
    for p in parts:
        name, f, job = p["name"], file_results.get(p["name"]), jobs.get(p["name"])
        if job != "success":
            out[name] = job or "failure"   # no job conclusion = not reported = red
        elif f == "skipped" and not p["if_exists"]:
            out[name] = "failure"
        elif f in OUTCOMES:
            out[name] = f
    return out


def skip_why(part):
    if part["if_exists"]:
        return f"no {part['if_exists']} in this commit, so '{part['label']}' was not run"
    return f"'{part['label']}' was skipped"


def effective_results(parts, results, assets):
    """A part whose step said success but left the files its asset_glob names out is a FAIL, not a pass:
    (results, {name: detail}). `assets` is [(part, path)]; symlinks and non-files do not count."""
    out, details = dict(results), {}
    for p in parts:
        if p["asset_glob"] and out.get(p["name"]) == "success" and not any(
                owner == p["name"] and _regular(path) for owner, path in assets):
            out[p["name"]] = "failure"
            details[p["name"]] = f"the step exited 0 but left no file matching {p['asset_glob']}"
    return out, details


def grade(parts, results, details=None, extra=()):
    """[(name, label, status, detail)] with status PASS | FAIL | SKIPPED. A required part that is not success is FAIL;
    a part with no reported result is FAIL (never a fake skip); only an explicit `skipped` is SKIPPED.
    `extra` names results that came from outside the parts (--result); they are required."""
    details = details or {}
    rows = []
    for name in extra:
        ok = results.get(name) == "success"
        rows.append((name, name, "PASS" if ok else "FAIL", "" if ok else f"result: {results.get(name) or 'not reported'}"))
    for p in parts:
        outcome = results.get(p["name"])
        if outcome == "success":
            rows.append((p["name"], p["label"], "PASS", ""))
        elif outcome == "skipped" and not p["required"]:
            rows.append((p["name"], p["label"], "SKIPPED", skip_why(p)))
        else:
            rows.append((p["name"], p["label"], "FAIL", details.get(p["name"]) or f"result: {outcome or 'not reported'}"))
    return rows


def collect_commits(api, rc, limit=MAX_COMMITS):
    """[(sha, subject, [pr text])] for main..rc (first-parent), and a note when the lookup was partial."""
    try:
        cmp_ = api.get(f"repos/{{repo}}/compare/main...{rc}")
    except ApiError as e:
        return [], f"could not list the commits ({e})"
    commits = cmp_.get("commits", [])
    note = ""
    if cmp_.get("total_commits", len(commits)) > len(commits):
        note = f"only the first {len(commits)} of {cmp_['total_commits']} commits are listed"
    rows = []
    for c in commits[-limit:]:
        sha = c["sha"]
        lines = ((c.get("commit") or {}).get("message") or "").splitlines()
        subject = next((l.strip() for l in lines if l.strip()), "(no commit message)")[:100]
        try:
            prs = [f"#{p['number']} ({p['head']['ref']})" for p in api.get(f"repos/{{repo}}/commits/{sha}/pulls")
                   if p.get("merged_at")]
        except ApiError:
            prs = ["PR lookup failed"]
        rows.append((sha[:7], subject, prs))
    return rows, note


def render_body(date, sha, rows, commits, note, run_url, assets, pr_url="", stale=()):
    bad = [r for r in rows if r[2] == "FAIL"]
    out = [f"# Release candidate `rc/{date}`", "",
           f"Commit `{sha[:7]}`. Status: **{'RED: ' + str(len(bad)) + ' part(s) failed' if bad else 'green'}**."
           + (f" Merge PR for the owner: {pr_url}." if pr_url else ""),
           f"Run: {run_url}", "", "## Checks and builds", "", "| Part | Result | Detail |", "|---|---|---|"]
    for _, label, status, detail in rows:
        out.append(f"| {label} | {status} | {('SKIPPED: ' + detail) if status == 'SKIPPED' else detail} |")
    out += ["", "## In this release candidate", ""]
    out += [f"- `{s}` {subj}" + (f" via {', '.join(prs)}" if prs else " (no merged PR found)") for s, subj, prs in commits] \
        or ["- No commits ahead of main."]
    if note:
        out.append(f"- _{note}_")
    out += ["", "## Files", ""] + ([f"- `{os.path.basename(p)}`" for _, p in assets] or ["- none besides this report"])
    if stale:
        out.append("- _Still attached from an EARLIER run of this release candidate (older commit, not rebuilt by this run): "
                   + ", ".join(f"`{n}`" for n in stale) + "_")
    out += ["", f"The owner approves by merging the `rc/{date} -> main` PR (squash). Rollback: revert that squash commit on main."]
    return "\n".join(out) + "\n"


def upload(tag, paths, runner=subprocess.run, repo=""):
    cmd = ["gh", "release", "upload", tag, *paths, "--clobber"] + (["-R", repo] if repo else [])
    out = runner(cmd, capture_output=True, text=True, timeout=600)
    if out.returncode != 0:
        raise ApiError(0, f"upload failed: {(out.stderr or '').strip()[:200]}")


def find_release(api, tag):
    """The release for tag (a DRAFT too), or None. `releases/tags/<tag>` hides drafts, so the list is read. Several
    matches (a draft left by a failed run next to a published one): a draft wins, it is the one still being built.
    Any API error propagates (never guess: a transient error must not lose a release and its files)."""
    found = [r for r in api.paged("repos/{repo}/releases") if isinstance(r, dict) and r.get("tag_name") == tag]
    found.sort(key=lambda r: not r.get("draft"))
    return found[0] if found else None


def choose_release(api, date):
    """(tag, release or None). The tag is rc-<date>, unless it is taken: then rc-<date>.2, rc-<date>.3, ... the first
    one that is not. Taken = a published release that is immutable or does not say (a missing `immutable` field is
    treated as immutable: GitHub then refuses any change and any upload), or a tag with NO release at all (left behind
    by a deleted release; an immutable tag name can never be used again)."""
    for n in range(1, 100):
        tag = f"rc-{date}" if n == 1 else f"rc-{date}.{n}"
        rel = find_release(api, tag)
        if rel:
            if not (not rel.get("draft") and rel.get("immutable", True)):
                return tag, rel
        elif not tag_exists(api, tag):
            return tag, None
    raise ApiError(0, f"no free release tag for rc-{date} up to .99")


def tag_exists(api, tag):
    """True when the tag ref exists. Only a definite 404 means no; any other error propagates (never guess)."""
    try:
        api.get(f"repos/{{repo}}/git/ref/tags/{tag}")
    except ApiError as e:
        if e.status == 404:
            return False
        raise
    return True


def publish_release(api, tag, sha, title, body, rel=None):
    """Create or update the pre-release as a DRAFT (immutable releases refuse uploads once published; the caller
    uploads, then publishes last). An existing release is UPDATED IN PLACE (its assets stay): when the tag points
    at an older rc commit it is moved to the new one (PATCH with force, the one tag this flow owns). A draft has no
    tag yet (publishing creates it from target_commitish). Only a lookup that definitively says nothing exists
    creates the release again; any other lookup error fails the run."""
    if rel is None:
        rel = find_release(api, tag)
    if not rel:
        return api.request("POST", "repos/{repo}/releases", {
            "tag_name": tag, "target_commitish": sha, "name": title, "body": body,
            "prerelease": True, "draft": True, "make_latest": "false"})
    try:
        tag_sha = api.get(f"repos/{{repo}}/git/ref/tags/{tag}")["object"]["sha"]
    except ApiError as e:
        if e.status != 404:
            raise ApiError(e.status, f"could not look up tag {tag} ({e.message}); not touching the release") from None
        tag_sha = None
    except (KeyError, TypeError):
        raise ApiError(0, f"unexpected answer when looking up tag {tag}; not touching the release") from None
    if tag_sha is None and not rel.get("draft"):
        api.request("POST", "repos/{repo}/git/refs", {"ref": f"refs/tags/{tag}", "sha": sha})
    elif tag_sha is not None and tag_sha != sha:
        api.request("PATCH", f"repos/{{repo}}/git/refs/tags/{tag}", {"sha": sha, "force": True})
    return api.request("PATCH", f"repos/{{repo}}/releases/{rel['id']}",
                       {"tag_name": tag, "target_commitish": sha, "name": title, "body": body,
                        "prerelease": True, "draft": True})


def ensure_pr(api, rc, date, release_url, status_line, assets=(), login="", label="rc"):
    """Open or refresh rc -> main. Returns (number or None, url or note)."""
    owner = api.repo.split("/")[0]
    url = f"https://github.com/{api.repo}"
    names = [os.path.basename(p) for _, p in assets if _regular(p)]
    files = f"the report and {len(names)} file(s)" if names else "the report"
    attribution = f'<!-- claude-projects-attribution: {{"github_login":"{login}"}} -->\n' if login else ""
    body = (attribution +
            f"Release candidate `{rc}` for the owner to approve. {status_line}\n\n"
            f"- Pre-release with {files}: {release_url}\n"
            f"- Merge this PR (squash) to put the RC on `main`.\n"
            f"- Rollback: revert the squash commit on `main`.\n")
    title = f"Release candidate {date}"
    existing = api.get(f"repos/{{repo}}/pulls?state=open&base=main&head={owner}:{rc}")
    try:
        if existing:
            n = existing[0]["number"]
            api.request("PATCH", f"repos/{{repo}}/pulls/{n}", {"title": title, "body": body})
        else:
            n = api.request("POST", "repos/{repo}/pulls", {"title": title, "head": rc, "base": "main", "body": body})["number"]
        api.request("POST", f"repos/{{repo}}/issues/{n}/labels", {"labels": [label]})
    except ApiError as e:
        return None, f"could not open or refresh the rc -> main PR ({e})"
    return n, f"{url}/pull/{n}"


def run(api, ref, sha, run_url, parts, results, assets, out_dir, uploader=None, refused=(), extra=(),
        login="", pr_label="rc", run_id=""):
    """Returns (exit code, messages). `assets` is [(part name or "", path)]; `refused` are paths already refused."""
    uploader = uploader or upload
    date = parse_ref(ref)
    if not date:
        return 2, [f"ref '{ref}' is not rc/<yyyy-mm-dd>; refusing (fail closed)"]
    if login and not LOGIN_RE.fullmatch(login):
        return 2, [f"attribution login '{login}' is not a GitHub login; refusing"]
    msgs, problems = [], []
    refused = list(refused)
    # the files come from a job that ran the rc commit's code: regular files only, never a link
    refused += [p for _, p in assets if os.path.islink(p)]
    assets = [(o, p) for o, p in assets if p not in refused]
    seen = set()
    kept = []
    for o, p in assets:
        if os.path.basename(p) in seen or os.path.basename(p) == f"rc-report-{date}.md":
            problems.append(f"asset '{p}' refused: its name is used twice (or is the report's name)")
        else:
            seen.add(os.path.basename(p))
            kept.append((o, p))
    assets = kept
    if refused:
        problems.append("asset(s) refused (a symlink, a folder, or not matching the part's asset_glob): " + ", ".join(refused))
    if run_id:   # the platform's word on every part job beats the files from the rc commit
        results = reconcile(parts, results, job_results(api, run_id, parts))
    results, details = effective_results(parts, results, assets)
    rows = grade(parts, results, details, extra)
    commits, note = collect_commits(api, ref)
    tag, rel0 = choose_release(api, date)
    new_names = {os.path.basename(p) for _, p in assets if _regular(p)} | {f"rc-report-{date}.md"}
    stale = sorted(a.get("name", "?") for a in (rel0 or {}).get("assets", []) if a.get("name") not in new_names)
    report = render_body(date, sha, rows, commits, note, run_url, assets, stale=stale)
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, f"rc-report-{date}.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report)
    rel = publish_release(api, tag, sha, f"Release candidate {date}", report, rel=rel0)
    release_url = f"https://github.com/{api.repo}/releases/tag/{tag}"
    upload_ok = True
    try:
        uploader(tag, [report_path] + [p for _, p in assets if _regular(p)], repo=api.repo)
    except ApiError as e:
        upload_ok = False
        problems.append(f"asset upload failed: {e}")
    missing = [p for _, p in assets if not os.path.isfile(p)]
    if missing:
        upload_ok = False
        problems.append("asset(s) not found: " + ", ".join(missing))
    red = any(r[2] == "FAIL" for r in rows)
    n, pr_note = ensure_pr(api, ref, date, release_url, "**RED, do not merge.**" if red else "All required parts green.",
                           assets, login, pr_label)
    pr_url = ""
    if n is None:
        problems.append(pr_note)
    else:
        pr_url = pr_note
        msgs.append(f"PR: {pr_note}")
    if upload_ok and n is None:
        problems.append(f"the rc -> main PR could not be opened, so the release {tag} is left as an unpublished DRAFT; run again to retry")
    elif upload_ok:   # publish LAST: an immutable release takes no upload after this. A failed upload leaves the draft.
        report = render_body(date, sha, rows, commits, note, run_url, assets, pr_url=pr_url, stale=stale)
        api.request("PATCH", f"repos/{{repo}}/releases/{rel['id']}", {"body": report, "draft": False, "prerelease": True})
    else:
        problems.append(f"the release {tag} is left as an unpublished DRAFT; run again to retry")
    msgs = [f"pre-release: {release_url}"] + msgs + [f"PROBLEM: {m}" for m in problems]
    return (1 if red or problems else 0), msgs


def main(argv=None, api=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--ref", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--run-url", default="")
    p.add_argument("--run-id", default="", help="Actions run id: read each part job's conclusion from the API; it wins over the files (needs actions: read)")
    p.add_argument("--parts", default="", help="file with the JSON list of part specs")
    p.add_argument("--parts-dir", default="", help="folder with rc-part-<name>/{outcome,files/}")
    p.add_argument("--result", action="append", default=[], help="NAME=OUTCOME of a required extra result")
    p.add_argument("--asset", action="append", default=[], help="extra file to attach")
    p.add_argument("--out-dir", default="rc-out")
    p.add_argument("--attribution-login", default="", help="GitHub login for the claude-projects attribution comment")
    p.add_argument("--pr-label", default="rc")
    a = p.parse_args(argv)
    try:
        parts = []
        if a.parts:
            with open(a.parts, encoding="utf-8") as f:
                parts = parse_parts(f.read())
        if a.run_id and not re.fullmatch(r"[0-9]{1,20}", a.run_id):
            raise ValueError(f"--run-id '{a.run_id}' is not digits")
        results = parse_results(a.result)
        extra = list(results)
        refused, assets = [], [("", x) for x in a.asset]
        if a.parts_dir:
            r2, assets2, refused = load_parts_dir(parts, a.parts_dir)
            results.update(r2)
            assets += assets2
        code, msgs = run(api or GhApi(), a.ref, a.sha, a.run_url, parts, results, assets, a.out_dir,
                         refused=refused, extra=extra, login=a.attribution_login, pr_label=a.pr_label, run_id=a.run_id)
    except (ValueError, OSError, ApiError) as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 1
    except (KeyError, TypeError, IndexError, AttributeError) as e:   # an answer that is not shaped as documented
        print(f"FAILED: unexpected GitHub answer ({type(e).__name__}: {e}); nothing guessed, run again or check the API",
              file=sys.stderr)
        return 1
    print("\n".join(msgs))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write("\n".join(f"- {m}" for m in msgs) + "\n")
    return code


if __name__ == "__main__":
    sys.exit(main())
