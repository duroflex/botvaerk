#!/usr/bin/env python3
"""Create the git tag toolkit-v<version> (called by .github/workflows/release-toolkit-tag.yml).

Usage: toolkit_tag.py --repo OWNER/NAME --version-file toolkit/VERSION --sha COMMIT [--gh gh]

Looks the tag up through `gh api`, which prints an error body on stdout and the status on stderr, so only the exit
code and the HTTP status tell the cases apart:
  - 404                        -> the tag is missing: create it at --sha
  - found, commit == --sha     -> nothing to do (exit 0)
  - found, commit != --sha     -> fail; a tag is never moved or deleted
  - any other error            -> fail (never guess "missing")
An annotated tag object is followed to the commit it points at; any other object type fails.

After ANY failed create, and after each failed fallback (before the next one, the release in particular), the ref is read again first: a create can half-succeed. If it now exists at --sha the run succeeds
(created by an earlier attempt); at another sha it fails with no side effects. Otherwise the request is repeated with
`gh api -i` and the HTTP status line, the permission/request/rate-limit headers and the body are printed (the token value is
always masked, lines starting with "::" are neutralised). The fallbacks run ONLY when that status is exactly 403 and the ref
is still absent, in order, stopping at the first that works: (1) an annotated tag object plus a ref to it, (2) a pre-release,
which creates the tag as a side effect. Any other status (422, 5xx, none) fails with the evidence and no fallback. Whatever
worked, the tag must then resolve to exactly --sha, else the run fails and nothing is deleted.
"""
import argparse
import json
import os
import re
import subprocess
import sys

VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class Failure(Exception):
    pass


def gh_get(gh, path):
    """Return ('ok', json) | ('missing', None); raise Failure on any other outcome."""
    r = subprocess.run([gh, "api", path], capture_output=True, text=True)
    if r.returncode == 0:
        try:
            return "ok", json.loads(r.stdout)
        except ValueError:
            raise Failure(scrub(f"unreadable answer for {path}: {r.stdout[:200]!r}"))
    if "HTTP 404" in r.stderr:
        return "missing", None
    raise Failure(scrub(f"gh api {path} failed (exit {r.returncode}): {(r.stderr or r.stdout).strip()[:300]}"))


def resolve_commit(gh, repo, obj):
    """The commit sha an object of a ref points at; follows annotated tag objects (max 5 levels)."""
    for _ in range(5):
        kind, sha = obj.get("type"), obj.get("sha")
        if kind == "commit":
            return sha
        if kind != "tag":
            raise Failure(scrub(f"tag points at a {kind!r} object, not a commit"))
        state, tag = gh_get(gh, f"repos/{repo}/git/tags/{sha}")
        if state != "ok":
            raise Failure(f"annotated tag object {sha} not found")
        obj = tag.get("object") or {}
    raise Failure("annotated tag chain too deep")


EVIDENCE_HEADERS = ("x-accepted-github-permissions", "x-github-request-id", "x-ratelimit-resource")


def mask(text):
    """Never print the token: mask its value and any Authorization header."""
    for name in ("GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(name)
        if value:
            text = text.replace(value, "***")
    return re.sub(r"(?im)^(authorization:).*$", r"\1 ***", text)


def neutralise(text):
    """Stop GitHub Actions workflow commands (::cmd::, ##[cmd]) in untrusted text from being interpreted."""
    return "\n".join(" \u200b" + l if l.lstrip().startswith(("::", "##[")) else l for l in text.split("\n"))


def scrub(text):
    return neutralise(mask(text))


def gh_post(gh, path, fields=None, payload=None, include=False):
    """POST through gh; returns the finished process. payload (a dict) is sent as the JSON body."""
    cmd = [gh, "api"] + (["-i"] if include else []) + [path]
    stdin = None
    if payload is not None:
        cmd += ["--input", "-"]
        stdin = json.dumps(payload)
    for k, v in (fields or {}).items():
        cmd += ["-f", f"{k}={v}"]
    return subprocess.run(cmd, capture_output=True, text=True, input=stdin)


WORKFLOWS_HINT = ("possible cause: GitHub refuses refs that point at a commit carrying .github/workflows changes when the token "
                  "lacks the `workflows` permission (GITHUB_TOKEN never has it): tag a commit without workflow changes, "
                  "or use a GitHub App / fine-grained token with workflows:write")


def print_evidence(r, out):
    """Print status line, the interesting headers and the body of a `gh api -i` answer (masked)."""
    text = scrub(r.stdout or "")
    head, _, body = text.replace("\r\n", "\n").partition("\n\n")
    lines = head.split("\n")
    out("::group::HTTP evidence for the failed create")
    out(f"status line: {lines[0] if lines and lines[0] else '(none)'}")
    seen = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip() for l in lines[1:] if ":" in l}
    for h in EVIDENCE_HEADERS:
        out(f"{h}: {seen.get(h, '(absent)')}")
    out(f"body: {body.strip()[:1000] or '(empty)'}")
    if r.stderr.strip():
        out(f"stderr: {scrub(r.stderr).strip()[:500]}")
    if status_of(r) == 403:
        out(WORKFLOWS_HINT)
    out("::endgroup::")


def status_of(r):
    m = re.match(r"HTTP/\S+\s+(\d{3})", (r.stdout or "").lstrip())
    return int(m.group(1)) if m else None


def fallback_annotated(gh, repo, tag, sha, out):
    r = gh_post(gh, f"repos/{repo}/git/tags", payload={"tag": tag, "message": tag, "object": sha, "type": "commit"})
    if r.returncode != 0:
        out(f"fallback annotated tag: creating the tag object failed: {scrub(r.stderr or r.stdout).strip()[:300]}")
        return False
    try:
        obj = json.loads(r.stdout)["sha"]
    except (ValueError, KeyError, TypeError):
        out("fallback annotated tag: unreadable tag object answer")
        return False
    r = gh_post(gh, f"repos/{repo}/git/refs", fields={"ref": f"refs/tags/{tag}", "sha": obj})
    if r.returncode != 0:
        out(f"fallback annotated tag: creating the ref failed: {scrub(r.stderr or r.stdout).strip()[:300]}")
        return False
    return True


def fallback_release(gh, repo, tag, sha, out):
    version = tag.split("-v", 1)[1]
    r = gh_post(gh, f"repos/{repo}/releases", payload={
        "tag_name": tag, "target_commitish": sha, "name": f"toolkit v{version}", "draft": False, "prerelease": True,
        "generate_release_notes": False,
        "body": f"Botvaerk toolkit v{version}. See CHANGELOG.md for what changed. Children pin the commit SHA of tag {tag}."})
    if r.returncode != 0:
        out(f"fallback release: failed: {scrub(r.stderr or r.stdout).strip()[:300]}")
        return False
    return True


_WROTE = []


def summary(text):
    _WROTE.append(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(mask(text) + "\n")


def verify(gh, repo, tag, sha):
    state, ref = gh_get(gh, f"repos/{repo}/git/ref/tags/{tag}")
    if state != "ok":
        raise Failure(f"{tag} was reported created but cannot be read back. Nothing was deleted.")
    got = resolve_commit(gh, repo, ref.get("object") or {})
    if got != sha:
        raise Failure(f"{tag} resolves to {got}, expected {sha}. Nothing was deleted; fix by hand.")


def existing_at(gh, repo, tag, sha, ref):
    """True if the existing tag resolves to sha; raise Failure (never move it) if it resolves elsewhere."""
    existing = resolve_commit(gh, repo, ref.get("object") or {})
    if existing == sha:
        return True
    raise Failure(f"Tag {tag} already exists at {existing}, not {sha}. Tags are never moved; bump toolkit/VERSION to a new version.")


def run(repo, version_file, sha, gh="gh", out=print):
    """Wrapper: every failure leaves at least one job summary line."""
    del _WROTE[:]
    try:
        _run(repo, version_file, sha, gh, out)
    except Failure as e:
        if not _WROTE:
            summary(f"toolkit tag FAILED: {scrub(str(e))}")
        raise


def _run(repo, version_file, sha, gh, out):
    with open(version_file) as f:
        version = "".join(f.read().split())
    if not VERSION_RE.match(version):
        raise Failure(f"{version_file} must be MAJOR.MINOR.PATCH, got: {version}")
    if not SHA_RE.match(sha or ""):
        raise Failure(f"--sha must be a full 40-hex commit sha, got: {sha}")
    tag = f"toolkit-v{version}"
    ref_url = f"repos/{repo}/git/ref/tags/{tag}"
    state, ref = gh_get(gh, ref_url)
    if state == "ok":
        if existing_at(gh, repo, tag, sha, ref):
            out(f"Tag {tag} already points at {sha}; nothing to do.")
            return
    ref_path = f"repos/{repo}/git/refs"
    fields = {"ref": f"refs/tags/{tag}", "sha": sha}

    def appeared(method="created by an earlier attempt (idempotent)"):
        """True if the ref now exists at sha (a failed create can half-succeed); fails loudly at another sha."""
        state, ref = gh_get(gh, ref_url)
        if state != "ok":
            return False
        existing_at(gh, repo, tag, sha, ref)
        out(f"Created {tag} at {sha} using: {method}")
        summary(f"toolkit tag `{tag}` exists at `{sha}` (method: {method})")
        return True

    r = gh_post(gh, ref_path, fields)
    if r.returncode == 0:
        out(f"Created {tag} at {sha}")
        summary(f"toolkit tag `{tag}` created at `{sha}` (method: lightweight tag via git/refs)")
        return
    out(f"creating {tag} failed: {scrub(r.stderr or r.stdout).strip()[:300]}")
    if appeared():
        return
    r = gh_post(gh, ref_path, fields, include=True)
    print_evidence(r, out)
    method = None
    if r.returncode == 0 and (status_of(r) or 201) < 300:
        method = "lightweight tag via git/refs (second attempt)"
    else:
        if appeared():
            return
        if status_of(r) != 403:
            summary(f"toolkit tag `{tag}` FAILED: create answered HTTP {status_of(r) or 'unknown'}, not 403; no fallback was tried. See the job log for the HTTP evidence.")
            raise Failure(f"could not create {tag}: status {status_of(r) or 'unknown'} is not a 403 permission refusal, so no fallback was tried; see the evidence above")
        for name, fn in (("annotated tag object + ref (git/tags)", fallback_annotated), ("pre-release (releases)", fallback_release)):
            out(f"Trying fallback: {name}")
            if fn(gh, repo, tag, sha, out):
                method = name
                break
            if appeared("annotated tag (ref appeared during fallback)"):
                return
    if method is None:
        summary(f"toolkit tag `{tag}` FAILED: lightweight tag, annotated tag and release all refused. See the job log for the HTTP evidence.")
        raise Failure(f"could not create {tag} by any method; see the evidence above")
    try:
        verify(gh, repo, tag, sha)
    except Failure as e:
        summary(f"toolkit tag `{tag}` FAILED verification after method: {method}. {scrub(str(e))}")
        raise
    out(f"Created {tag} at {sha} using: {method}")
    summary(f"toolkit tag `{tag}` created at `{sha}` (method: {method})")


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--repo", required=True)
    p.add_argument("--version-file", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--gh", default="gh")
    a = p.parse_args(argv)
    try:
        run(a.repo, a.version_file, a.sha, a.gh)
    except (Failure, OSError) as e:
        print(f"::error::{scrub(str(e))}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
