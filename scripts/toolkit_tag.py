#!/usr/bin/env python3
"""Create the git tag toolkit-v<version> (called by .github/workflows/release-toolkit-tag.yml).

Usage: toolkit_tag.py --repo OWNER/NAME --version-file toolkit/VERSION --sha COMMIT [--gh gh]

Looks the tag up through the forge on the `gh` CLI. `gh api` prints an error body on stdout and the status on stderr, so only the exit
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
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "toolkit"))
from botvaerk_forge import ForgeError, open_forge  # noqa: E402

VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


class Failure(Exception):
    pass


def lookup(call, arg):
    """call(arg) of the forge, its error made safe to print."""
    try:
        return call(arg)
    except ForgeError as e:
        raise Failure(scrub(e.message)) from None


def resolve_commit(forge, obj):
    """The commit sha an object of a ref points at; follows annotated tag objects (max 5 levels)."""
    for _ in range(5):
        kind, sha = obj.get("type"), obj.get("sha")
        if kind == "commit":
            return sha
        if kind != "tag":
            raise Failure(scrub(f"tag points at a {kind!r} object, not a commit"))
        obj = lookup(forge.tag_object, sha)
        if obj is None:
            raise Failure(f"annotated tag object {sha} not found")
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


WORKFLOWS_HINT = ("possible cause: GitHub refuses refs that point at a commit carrying .github/workflows changes when the token "
                  "lacks the `workflows` permission (GITHUB_TOKEN never has it): tag a commit without workflow changes, "
                  "or use a GitHub App / fine-grained token with workflows:write")


def print_evidence(r, out):
    """Print status line, the interesting headers and the body of the host's answer (masked)."""
    lines = [scrub(line) for line in r.head]
    out("::group::HTTP evidence for the failed create")
    out(f"status line: {lines[0] if lines and lines[0] else '(none)'}")
    seen = {l.split(":", 1)[0].strip().lower(): l.split(":", 1)[1].strip() for l in lines[1:] if ":" in l}
    for h in EVIDENCE_HEADERS:
        out(f"{h}: {seen.get(h, '(absent)')}")
    out(f"body: {scrub(r.body).strip()[:1000] or '(empty)'}")
    if r.error.strip():
        out(f"stderr: {scrub(r.error).strip()[:500]}")
    if r.status == 403:
        out(WORKFLOWS_HINT)
    out("::endgroup::")


def fallback_annotated(forge, tag, sha, out):
    r = forge.create_annotated_tag(tag, sha)
    if not r.ok:
        step, sep, said = r.error.partition(": ")
        out(f"fallback annotated tag: {step}{sep}{scrub(said)[:300]}")
    return r.ok


def fallback_release(forge, tag, sha, out):
    version = tag.split("-v", 1)[1]
    r = forge.create_prerelease(tag, sha, f"toolkit v{version}",
                                f"Botvaerk toolkit v{version}. See CHANGELOG.md for what changed. Children pin the commit SHA of tag {tag}.")
    if not r.ok:
        out(f"fallback release: failed: {scrub(r.error or r.body).strip()[:300]}")
    return r.ok


_WROTE = []


def summary(text):
    _WROTE.append(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write(mask(text) + "\n")


def verify(forge, tag, sha):
    obj = lookup(forge.tag_ref, tag)
    if obj is None:
        raise Failure(f"{tag} was reported created but cannot be read back. Nothing was deleted.")
    got = resolve_commit(forge, obj)
    if got != sha:
        raise Failure(f"{tag} resolves to {got}, expected {sha}. Nothing was deleted; fix by hand.")


def existing_at(forge, tag, sha, obj):
    """True if the existing tag resolves to sha; raise Failure (never move it) if it resolves elsewhere."""
    existing = resolve_commit(forge, obj)
    if existing == sha:
        return True
    raise Failure(f"Tag {tag} already exists at {existing}, not {sha}. Tags are never moved; bump toolkit/VERSION to a new version.")


def run(repo, version_file, sha, gh=None, out=print):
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
    forge = open_forge(repo, **({"gh": gh} if gh else {}))
    obj = lookup(forge.tag_ref, tag)
    if obj is not None:
        if existing_at(forge, tag, sha, obj):
            out(f"Tag {tag} already points at {sha}; nothing to do.")
            return

    def appeared(method="created by an earlier attempt (idempotent)"):
        """True if the ref now exists at sha (a failed create can half-succeed); fails loudly at another sha."""
        obj = lookup(forge.tag_ref, tag)
        if obj is None:
            return False
        existing_at(forge, tag, sha, obj)
        out(f"Created {tag} at {sha} using: {method}")
        summary(f"toolkit tag `{tag}` exists at `{sha}` (method: {method})")
        return True

    r = forge.create_tag(tag, sha)
    if r.ok:
        out(f"Created {tag} at {sha}")
        summary(f"toolkit tag `{tag}` created at `{sha}` (method: lightweight tag via git/refs)")
        return
    out(f"creating {tag} failed: {scrub(r.error or r.body).strip()[:300]}")
    if appeared():
        return
    r = forge.create_tag(tag, sha, with_headers=True)
    print_evidence(r, out)
    method = None
    if r.ok and (r.status or 201) < 300:
        method = "lightweight tag via git/refs (second attempt)"
    else:
        if appeared():
            return
        if r.status != 403:
            summary(f"toolkit tag `{tag}` FAILED: create answered HTTP {r.status or 'unknown'}, not 403; no fallback was tried. See the job log for the HTTP evidence.")
            raise Failure(f"could not create {tag}: status {r.status or 'unknown'} is not a 403 permission refusal, so no fallback was tried; see the evidence above")
        for name, fn in (("annotated tag object + ref (git/tags)", fallback_annotated), ("pre-release (releases)", fallback_release)):
            out(f"Trying fallback: {name}")
            if fn(forge, tag, sha, out):
                method = name
                break
            if appeared("annotated tag (ref appeared during fallback)"):
                return
    if method is None:
        summary(f"toolkit tag `{tag}` FAILED: lightweight tag, annotated tag and release all refused. See the job log for the HTTP evidence.")
        raise Failure(f"could not create {tag} by any method; see the evidence above")
    try:
        verify(forge, tag, sha)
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
    p.add_argument("--gh", help="the gh program to use")
    a = p.parse_args(argv)
    try:
        run(a.repo, a.version_file, a.sha, a.gh)
    except (Failure, OSError) as e:
        print(f"::error::{scrub(str(e))}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
