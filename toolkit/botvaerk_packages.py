#!/usr/bin/env python3
"""Botvaerk package mirror: list, collect and install exactly the files that lock files pin.

Standard library only; `npm` and `pip` are run as they are. Docs: toolkit/docs/package-mirror.md.

    python3 toolkit/botvaerk_packages.py plan LOCK...
    python3 toolkit/botvaerk_packages.py collect --out DIR [--platform TAG --python-version V] LOCK...
    python3 toolkit/botvaerk_packages.py npm-ci --from SOURCE [--dir PROJECT] [-- npm args]
    python3 toolkit/botvaerk_packages.py pip-install --from SOURCE -r REQUIREMENTS [-- pip args]

LOCK is a package-lock.json (lockfileVersion 2 or 3) or a pip requirements file in which every requirement is `==` with
`--hash=sha256:`. SOURCE is a folder, or `release:<owner>/<repo>@<tag>` (the assets of that GitHub release).
Fail closed: anything that cannot be checked against the lock is refused before npm or pip is started.
"""
import argparse
import base64
import hashlib
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
from pathlib import Path

NPM_REGISTRY = "https://registry.npmjs.org/"
PIP_INDEX = "https://pypi.org/simple/"

_NPM_NAME = r"(?:@[A-Za-z0-9~-][A-Za-z0-9._~-]*/)?[A-Za-z0-9~-][A-Za-z0-9._~-]*"
_NPM_KEY = re.compile(rf"(?:node_modules/{_NPM_NAME}/)*node_modules/({_NPM_NAME})")
_NPM_URL = re.compile(rf"{re.escape(NPM_REGISTRY)}{_NPM_NAME}/-/[A-Za-z0-9._~+-]+\.tgz")
_REQUIREMENT = re.compile(
    r"(?P<name>[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?)\s*(?:\[[A-Za-z0-9._, -]*\])?\s*==\s*"
    r"(?P<version>[A-Za-z0-9._+!-]+)\s*(?:;(?P<marker>.*?))?(?P<hashes>(?:\s+--hash[= ]sha256:[0-9a-f]{64})*)\s*")
_COMMENT = re.compile(r"(^|\s+)#.*$")
_WHEEL = re.compile(r"(?P<name>[A-Za-z0-9._]+)-(?P<version>[A-Za-z0-9._+!]+)(?:-\d[A-Za-z0-9._]*)?"
                    r"(?:-[A-Za-z0-9._]+){3}\.whl")
_ASSET_SAFE = re.compile(r"[A-Za-z0-9._-]+")   # characters a GitHub release asset name keeps unchanged
_RELEASE = re.compile(r"release:([A-Za-z0-9._-]+)/([A-Za-z0-9._-]+)@(.+)")
_TAG = re.compile(r"[A-Za-z0-9._+@=,/-]+")


class Refusal(Exception):
    """Something cannot be checked, or does not check out. The message names it and says what to do."""


# ---- lock files -------------------------------------------------------------------------------------------------

def read_lock(path):
    """The files a lock file needs, as dicts with type, name, version, filename, url and hashes."""
    try:
        text = Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as e:
        raise Refusal(f"{path}: cannot read the lock file ({e})") from None
    return _npm_lock(path, text) if text.lstrip().startswith("{") else _pip_lock(path, text)


def _npm_lock(path, text):
    try:
        lock = json.loads(text)
    except ValueError as e:
        raise Refusal(f"{path}: not valid JSON ({e}); regenerate it with npm") from None
    if lock.get("lockfileVersion") not in (2, 3) or not isinstance(lock.get("packages"), dict):
        raise Refusal(f"{path}: need lockfileVersion 2 or 3; regenerate it with npm 7 or newer")
    found, by_url = {}, {}
    for key, pkg in lock["packages"].items():
        if key == "":
            continue
        if pkg.get("link"):
            raise Refusal(f"{path}: {key} is a link (workspace or file: dependency), which a mirror cannot check; "
                          "depend on a published version instead")
        m = _NPM_KEY.fullmatch(key)
        name = pkg.get("name") or (m.group(1) if m else key)
        if not m or not re.fullmatch(_NPM_NAME, str(name)):
            raise Refusal(f"{path}: {key!r} is not a package inside node_modules; "
                          "remove the workspace or file: dependency, or fix the name")
        version, url = str(pkg.get("version", "")), pkg.get("resolved")
        if pkg.get("inBundle") and not url and key.count("node_modules/") > 1:
            continue   # shipped inside its parent's tarball, which is checked
        if not url:
            raise Refusal(f"{path}: {name} has no `resolved` URL; delete node_modules and the lock, then "
                          "run `npm install --package-lock-only` against the public registry")
        if not _NPM_URL.fullmatch(str(url)):
            raise Refusal(f"{path}: {name} comes from {url}, not from {NPM_REGISTRY}; depend on a public registry version")
        hashes = sorted(h for h in str(pkg.get("integrity", "")).split() if h.startswith("sha512-"))
        if not hashes:
            raise Refusal(f"{path}: {name} has no sha512 `integrity`; regenerate its lock entry against the public registry")
        if not re.fullmatch(r"[0-9A-Za-z.+-]+", version):
            raise Refusal(f"{path}: {name} has no usable version ({version!r}); regenerate the lock")
        try:
            digest = base64.b64decode(hashes[0][7:], validate=True).hex()
        except ValueError:
            raise Refusal(f"{path}: {name} has a malformed `integrity`; regenerate the lock") from None
        first, locked = by_url.setdefault(url, (key, hashes))
        if locked != hashes:
            raise Refusal(f"{path}: {first} and {key} have the same URL {url} but a different `integrity`; "
                          "regenerate the lock")
        flat = name.lstrip("@").replace("/", "__")
        filename = re.sub(r"[^A-Za-z0-9._-]", "_", f"{flat}-{version}") + f".{digest[:16]}.tgz"
        found[(filename, url)] = {"type": "npm", "name": name, "version": version, "filename": filename, "url": url,
                                  "hashes": hashes, "optional": bool(pkg.get("optional")),
                                  "os": pkg.get("os"), "cpu": pkg.get("cpu")}
    return list(found.values())


def _logical_lines(text):
    """Join `\\` continuations the way pip does (a comment line never continues) and strip comments."""
    joined, parts = [], []
    for line in text.splitlines():
        if line.endswith("\\") and not _COMMENT.match(line):
            parts.append(line.rstrip("\\"))
        else:
            joined.append("".join(parts) + (" " + line if _COMMENT.match(line) else line))
            parts = []
    joined.append("".join(parts))
    return [s for s in (_COMMENT.sub("", line).strip() for line in joined) if s]


def _pip_lock(path, text):
    found = []
    for line in _logical_lines(text):
        if line.startswith("-"):
            if re.fullmatch(rf"--require-hashes|--only-binary[= ]\S+|(--index-url|-i)[= ]{re.escape(PIP_INDEX.rstrip('/'))}/?",
                            line):
                continue
            raise Refusal(f"{path}: option `{line}` is not allowed; keep only pinned requirements "
                          "(give each requirements file on its own instead of -r)")
        m = _REQUIREMENT.fullmatch(line)
        name = re.split(r"[\s=<>!~;@\[]", line, maxsplit=1)[0]
        if not m or "--" in (m["marker"] or "") or "$" in (m["marker"] or ""):
            raise Refusal(f"{path}: {name}: not an exact `name==version` requirement from PyPI (URLs, paths, VCS and "
                          "version ranges cannot be checked); pin it with `==` and `--hash=sha256:`")
        hashes = re.findall(r"sha256:[0-9a-f]{64}", m["hashes"])
        if not hashes:
            raise Refusal(f"{path}: {name} has no `--hash=sha256:`; regenerate the file with hashes "
                          "(pip-compile --generate-hashes)")
        found.append({"type": "pip", "name": m["name"], "version": m["version"], "filename": None, "url": None,
                      "hashes": hashes, "marker": (m["marker"] or "").strip() or None})
    return found


def _canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def _version_key(version):
    """Loose form, so `1.0`, `1.0.0` and `v1.00` count as one version."""
    parts = [str(int(p)) if p.isdigit() else p for p in version.lower().lstrip("v").split(".")]
    while len(parts) > 1 and parts[-1] == "0":
        parts.pop()
    return ".".join(parts)


def _wheel_of(filename, requirement):
    """The wheel's version key if `filename` is a wheel of the required project, else None."""
    m = _WHEEL.fullmatch(filename)
    return _version_key(m["version"]) if m and _canonical(m["name"]) == _canonical(requirement["name"]) else None


def _sha256(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _check_npm(data, entry, where):
    if "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode() not in entry["hashes"]:
        raise Refusal(f"{entry['name']}@{entry['version']}: {where} does not match the lock's sha512; "
                      "delete that file and collect it again")


# ---- sources ----------------------------------------------------------------------------------------------------

def _release_assets(repo, tag, wanted, into):
    """Download the assets of the release `tag` whose names `wanted` accepts."""
    from botvaerk_forge import ForgeError, open_forge
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""   # "": anonymous, never the gh CLI
    try:
        forge = open_forge(repo, token)
        release = forge.release_by_tag(tag)
        for asset in forge.release_assets(release["id"]):
            name = asset["name"]
            if _ASSET_SAFE.fullmatch(name) and not name.startswith(".") and wanted(name):
                (into / name).write_bytes(forge.asset_bytes(asset["id"]))
    except (ForgeError, OSError) as e:
        hint = "check the tag, that the release is published, and set GH_TOKEN for a private repository"
        raise Refusal(f"cannot read release {tag!r} of {repo}: {e}; {hint}") from None


def _open_source(source, wanted, scratch):
    """{file name: path} of the files in `source` that `wanted` accepts."""
    m = _RELEASE.fullmatch(source)
    if m:
        owner, repo, tag = m.groups()
        if {owner, repo} & {".", ".."} or not _TAG.fullmatch(tag) or {"", ".", ".."} & set(tag.split("/")):
            raise Refusal(f"{source}: not a valid owner, repo or tag; "
                          "write it as release:<owner>/<repo>@<tag> with the release's real names")
        folder = scratch / "download"
        folder.mkdir()
        _release_assets(f"{owner}/{repo}", tag, wanted, folder)
    elif source.startswith("release:"):
        raise Refusal(f"{source}: write it as release:<owner>/<repo>@<tag>")
    else:
        folder = Path(source)
        if not folder.is_dir():
            raise Refusal(f"{source}: no such folder (or use release:<owner>/<repo>@<tag>)")
    return {p.name: p for p in folder.iterdir() if p.is_file() and wanted(p.name)}


# ---- plan and collect -------------------------------------------------------------------------------------------

def plan(locks):
    return [entry for lock in locks for entry in read_lock(lock)]


def _fetch(url):
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def _pip_env():
    """The caller's environment without anything that adds or replaces a package source."""
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ("PIP_INDEX_URL", "PIP_EXTRA_INDEX_URL", "PIP_FIND_LINKS", "PIP_NO_INDEX")}
    env["PIP_CONFIG_FILE"] = os.devnull
    return env


def collect(out, locks, platforms=(), python_version=None):
    """Download the locked files into `out`; nothing is written there unless every file checks out."""
    entries = {lock: read_lock(lock) for lock in locks}   # refuse before the first download
    if any(e["type"] == "pip" for found in entries.values() for e in found) and not (platforms and python_version):
        raise Refusal("a pip requirements file needs --platform and --python-version of the machine that will install, "
                      "for example --platform manylinux_2_28_x86_64 --python-version 3.13")
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp, "files")
        stage.mkdir()
        for number, (lock, found) in enumerate(entries.items()):
            if found and found[0]["type"] == "npm":
                for e in found:
                    try:
                        data = _fetch(e["url"])
                    except OSError as err:
                        raise Refusal(f"{e['name']}@{e['version']}: cannot download {e['url']} ({err}); "
                                      "run collect where the public registry is reachable") from None
                    _check_npm(data, e, "the download")
                    (stage / e["filename"]).write_bytes(data)
            elif found:
                _pip_download(lock, found, Path(tmp, f"pip{number}"), stage, platforms, python_version)
        out = Path(out)
        out.mkdir(parents=True, exist_ok=True)
        for path in stage.iterdir():
            shutil.copyfile(path, out / path.name)
    sums = [f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n"
            for p in sorted(out.iterdir()) if p.suffix in (".tgz", ".whl")]
    (out / "SHA256SUMS").write_text("".join(sums), encoding="utf-8")
    return len(sums)


def _pip_download(lock, requirements, into, stage, platforms, python_version):
    command = [sys.executable, "-m", "pip", "download", "--require-hashes", "--no-deps", "--only-binary=:all:",
               "--disable-pip-version-check", "--index-url", PIP_INDEX, "--python-version", python_version,
               *(f"--platform={p}" for p in platforms), "--dest", str(into), "-r", str(lock)]
    if subprocess.run(command, env=_pip_env(), stdout=sys.stderr).returncode != 0:
        raise Refusal(f"{lock}: pip download failed (its message above names the package); check that it has a wheel "
                      "for that platform and Python version, and that the lock lists that wheel's hash")
    for path in sorted(into.glob("*")):
        data = path.read_bytes()
        if not any(_wheel_of(path.name, r) and _sha256(data) in r["hashes"] for r in requirements):
            raise Refusal(f"{path.name}: the download does not match any hash in {lock}; check the lock")
        if not _ASSET_SAFE.fullmatch(path.name):
            raise Refusal(f"{path.name}: this name would be changed as a release asset; pin a version without + or !")
        (stage / path.name).write_bytes(data)


# ---- npm ci -----------------------------------------------------------------------------------------------------

class _Mirror(http.server.ThreadingHTTPServer):
    """Serves the verified tarballs on a random localhost port, at the registry's own paths."""

    daemon_threads = True

    def __init__(self, files):
        self.files, self.missed = files, []
        super().__init__(("127.0.0.1", 0), _Handler)
        self.url = f"http://127.0.0.1:{self.server_address[1]}/"


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.server.files.get(urllib.parse.unquote(self.path.split("?")[0]))
        if path is None:
            self.server.missed.append(self.path)
            self.send_error(404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def npm_ci(source, project=".", extra=()):
    project = Path(project)
    lock = next((project / n for n in ("npm-shrinkwrap.json", "package-lock.json") if (project / n).is_file()), None)
    if lock is None:
        raise Refusal(f"{project}: no package-lock.json; point --dir at the project folder")
    entries = read_lock(lock)
    if any(e["type"] != "npm" for e in entries):
        raise Refusal(f"{lock}: not an npm lock file")
    npm = shutil.which("npm")
    if not npm:
        raise Refusal("npm is not on PATH; install Node.js first")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        have = _open_source(source, {e["filename"] for e in entries}.__contains__, tmp)
        stage = tmp / "verified"
        stage.mkdir()
        served = {}
        for e in entries:
            if e["filename"] not in have:
                raise Refusal(f"{e['name']}@{e['version']}: {e['filename']} is missing from {source}; "
                              "run collect on this lock and add the file")
            data = have[e["filename"]].read_bytes()
            _check_npm(data, e, f"{e['filename']} in {source}")
            (stage / e["filename"]).write_bytes(data)
            served[urllib.parse.urlsplit(e["url"]).path] = stage / e["filename"]
        server = _Mirror(served)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            scopes = sorted({e["name"].split("/")[0] for e in entries if e["name"].startswith("@")})
            # our settings come last, so they win over the user's npmrc, environment and extra arguments
            command = [npm, "ci", *extra, "--ignore-scripts", "--no-audit", "--no-fund", "--no-update-notifier",
                       "--offline=false", "--replace-registry-host=npmjs", "--noproxy=127.0.0.1",
                       f"--cache={tmp / 'cache'}", f"--registry={server.url}",
                       *(f"--{s}:registry={server.url}" for s in scopes)]
            code = subprocess.run(command, cwd=project).returncode
        finally:
            server.shutdown()
            server.server_close()
        if code != 0:
            asked = f" npm also asked for {', '.join(server.missed)}, which the lock does not list." if server.missed else ""
            raise Refusal(f"npm ci failed (exit {code}), see its message above.{asked} "
                          "Check that package.json and the lock agree.")


# ---- pip install ------------------------------------------------------------------------------------------------

def pip_install(source, requirements_file, extra=()):
    requirements = read_lock(requirements_file)
    if any(r["type"] != "pip" for r in requirements):
        raise Refusal(f"{requirements_file}: not a pip requirements file")

    def wanted(name):
        return any(_wheel_of(name, r) for r in requirements)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        have = {name: path.read_bytes() for name, path in _open_source(source, wanted, tmp).items()}
        stage = tmp / "verified"
        stage.mkdir()
        for r in requirements:
            matched = False
            for name, data in have.items():
                version = _wheel_of(name, r)
                if version is None:
                    continue
                if _sha256(data) in r["hashes"]:
                    (stage / name).write_bytes(data)
                    matched = True
                elif version == _version_key(r["version"]) and not any(
                        _wheel_of(name, other) and _sha256(data) in other["hashes"] for other in requirements):
                    raise Refusal(f"{r['name']}=={r['version']}: {name} in {source} does not match any hash in the lock; "
                                  "delete that file and collect it again")
            # with a marker the requirement may not apply here; pip decides, before it installs anything
            if not matched and not r["marker"]:
                raise Refusal(f"{r['name']}=={r['version']}: no wheel in {source}; run collect on this requirements "
                              "file for this platform and Python version and add the file")
        command = [sys.executable, "-m", "pip", "install", *extra, "--no-index", "--find-links", str(stage),
                   "--require-hashes", "--only-binary=:all:", "--disable-pip-version-check",
                   "-r", str(requirements_file)]
        code = subprocess.run(command, env=_pip_env()).returncode
        if code != 0:
            raise Refusal(f"pip install failed (exit {code}); if its message above names a package, run collect for this "
                          "platform and Python version")


# ---- command line -----------------------------------------------------------------------------------------------

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    cut = argv.index("--") if "--" in argv else len(argv)
    argv, extra = argv[:cut], argv[cut + 1:]
    parser = argparse.ArgumentParser(prog="botvaerk_packages.py", description="Mirror and install locked packages.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("plan", help="list the files the lock files need, as JSON").add_argument("locks", nargs="+")
    c = sub.add_parser("collect", help="download those files from the public registry and check them")
    c.add_argument("--out", required=True)
    c.add_argument("--platform", action="append", default=[], help="pip platform tag of the installing machine; repeatable")
    c.add_argument("--python-version", help="Python version of the installing machine")
    c.add_argument("locks", nargs="+")
    n = sub.add_parser("npm-ci", help="npm ci from a folder or release")
    n.add_argument("--from", dest="source", required=True)
    n.add_argument("--dir", default=".")
    p = sub.add_parser("pip-install", help="pip install from a folder or release")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("-r", dest="requirements", required=True)
    args = parser.parse_args(argv)
    if extra and args.command not in ("npm-ci", "pip-install"):
        parser.error("only npm-ci and pip-install take arguments after --")
    try:
        if args.command == "plan":
            print(json.dumps(plan(args.locks), indent=2))
        elif args.command == "collect":
            count = collect(args.out, args.locks, args.platform, args.python_version)
            print(f"{args.out}: {count} files and SHA256SUMS")
        elif args.command == "npm-ci":
            npm_ci(args.source, args.dir, extra)
        else:
            pip_install(args.source, args.requirements, extra)
    except Refusal as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
