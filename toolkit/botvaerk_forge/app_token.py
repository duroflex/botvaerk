"""Mint a short-lived GitHub App installation token for the pushes of the merge bot (no third-party action).

Standard library plus the `openssl` binary: an RS256 JWT is signed with the App's private key, the installation of this
repository is looked up (`GET /repos/{owner}/{repo}/installation`) and a token is requested
(`POST /app/installations/{id}/access_tokens`) narrowed to this one repository and to `contents: write` + `workflows: write`.
GitHub makes such a token valid for 1 hour. The key is read from the environment (never argv), written to a 0600 file in a
private temp directory for `openssl` and removed again; neither key nor token is ever printed (the token is masked first).
"""
import base64
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from botvaerk_forge.github import _SameHostAuth

API = "https://api.github.com"
PERMISSIONS = {"contents": "write", "workflows": "write"}


class MintError(Exception):
    pass


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def normalise_key(key):
    """A PEM pasted into a secret may carry literal backslash-n instead of newlines."""
    key = (key or "").strip()
    if "\\n" in key and "\n" not in key:
        key = key.replace("\\n", "\n")
    if "BEGIN" not in key or "PRIVATE KEY" not in key:
        raise MintError("the App private key is not a PEM private key")
    return key + "\n"


def build_jwt(app_id, key, now=None, sign=None):
    """RS256 JWT of a GitHub App: issued 60 s in the past (clock drift), valid 9 minutes (GitHub allows 10)."""
    now = int(time.time() if now is None else now)
    head = b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = b64url(json.dumps({"iat": now - 60, "exp": now + 540, "iss": str(app_id)}, separators=(",", ":")).encode())
    signing_input = f"{head}.{body}".encode()
    return f"{head}.{body}.{b64url((sign or openssl_sign)(normalise_key(key), signing_input))}"


def openssl_sign(key, data):
    with tempfile.TemporaryDirectory() as d:   # mkdtemp is 0700; the key file is 0600 and gone when the block ends
        path = os.path.join(d, "key.pem")
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key)
        try:
            done = subprocess.run(["openssl", "dgst", "-sha256", "-sign", path], input=data, capture_output=True, check=True)
        except (subprocess.CalledProcessError, FileNotFoundError):
            raise MintError("openssl could not sign the JWT (is the private key valid?)") from None   # stderr may name the key file
        return done.stdout


def http(method, path, jwt, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None, headers={
        "Authorization": f"Bearer {jwt}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "botvaerk-merge-bot", "Content-Type": "application/json"})
    try:
        with urllib.request.build_opener(_SameHostAuth).open(req, timeout=30) as r:  # redirects as in HttpApi
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise MintError(f"{method} {path} answered HTTP {e.code}: {e.read().decode(errors='replace')[:200]}") from None
    except urllib.error.URLError as e:
        raise MintError(f"{method} {path} failed: {e.reason}") from None


def mint(app_id, key, repo, now=None, send=http, sign=None):
    """Installation token for `repo` ("owner/name"), narrowed to it and to PERMISSIONS."""
    jwt = build_jwt(app_id, key, now, sign)
    installation = send("GET", f"/repos/{repo}/installation", jwt)
    if not installation.get("id"):
        raise MintError(f"the App is not installed on {repo}")
    made = send("POST", f"/app/installations/{installation['id']}/access_tokens", jwt,
                {"repositories": [repo.split("/", 1)[1]], "permissions": dict(PERMISSIONS)})
    if not made.get("token"):
        raise MintError("GitHub returned no installation token")
    return made["token"]


def main(env=None, out=None, send=http):
    env = os.environ if env is None else env
    out = sys.stdout if out is None else out
    app_key = env.pop("PUSH_APP_PRIVATE_KEY", "")   # out of the process environment now, so the openssl child cannot inherit it
    try:
        token = mint(env.get("PUSH_APP_ID", "").strip(), app_key, env.get("GITHUB_REPOSITORY", ""), send=send)
    except MintError as e:
        print(f"error: could not mint the App token: {e}", file=sys.stderr)
        return 2
    print(f"::add-mask::{token}", file=out)
    return token


if __name__ == "__main__":   # `python3 -m botvaerk_forge.app_token`: prints only the add-mask line (a smoke test); the bot mints in-process
    sys.exit(0 if isinstance(main(), str) else 2)
