"""botvaerk_packages: fixtures are generated here; nothing leaves this machine."""
import base64
import contextlib
import gzip
import hashlib
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import unittest
import zipfile
from functools import partial
from importlib.util import find_spec
from pathlib import Path
from unittest import mock

import botvaerk_packages as pk
from botvaerk_forge import ForgeError, GitHubForge, HttpApi

SCRIPT = str(Path(pk.__file__))
PYVER = f"{sys.version_info[0]}.{sys.version_info[1]}"
NODE_OS = {"linux": "linux", "darwin": "darwin", "win32": "win32"}.get(sys.platform, "linux")


def tgz(name, version="1.0.0", extra=None):
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for path, text in (("package.json", json.dumps({"name": name, "version": version, **(extra or {})})),
                           ("index.js", "module.exports = 1;\n")):
            info = tarfile.TarInfo("package/" + path)
            info.size = len(text.encode())
            tar.addfile(info, io.BytesIO(text.encode()))
    return buf.getvalue()


def integrity(data):
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def npm_entry(name, data, version="1.0.0", **more):
    base = name.split("/")[-1]
    return {"version": version, "resolved": f"{pk.NPM_REGISTRY}{name}/-/{base}-{version}.tgz",
            "integrity": integrity(data), **more}


def wheel(name, version="1.0.0"):
    info = f"{name}-{version}.dist-info"
    files = {f"{name}/__init__.py": "X = 1\n",
             f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n",
             f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n"}
    record = "".join(
        f"{p},sha256={base64.urlsafe_b64encode(hashlib.sha256(t.encode()).digest()).decode().rstrip('=')},{len(t)}\n"
        for p, t in files.items())
    files[f"{info}/RECORD"] = record + f"{info}/RECORD,,\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for path, text in files.items():
            z.writestr(path, text)
    return f"{name}-{version}-py3-none-any.whl", buf.getvalue()


def requirement(name, data, version="1.0.0"):
    return f"{name}=={version} \\\n    --hash=sha256:{hashlib.sha256(data).hexdigest()}\n    # via something\n"


def quiet_run(run, command, **kwargs):
    return run(command, **{**kwargs, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL})


@contextlib.contextmanager
def serve(answer):
    """A localhost server; `answer(handler)` returns (status, headers, body). Yields (url, requests seen)."""
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            status, headers, body = answer(self)
            self.send_response(status)
            for k, v in {**headers, "Content-Length": str(len(body))}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        do_CONNECT = do_GET

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", seen
    finally:
        server.shutdown()
        server.server_close()


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.mirror = self.tmp / "mirror"
        self.mirror.mkdir()

    def write(self, name, text):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def npm_project(self, packages, deps=None, **root):
        deps = deps or {}
        self.write("app/package.json", json.dumps({"name": "app", "version": "1.0.0", "dependencies": deps, **root}))
        lock = {"name": "app", "version": "1.0.0", "lockfileVersion": 3, "requires": True,
                "packages": {"": {"name": "app", "version": "1.0.0", "dependencies": deps, **root}, **packages}}
        return self.write("app/package-lock.json", json.dumps(lock))

    def fill_mirror(self, lock, blobs):
        """Put the fixture bytes in the mirror under the names collect would give them."""
        for e in pk.read_lock(lock):
            (self.mirror / e["filename"]).write_bytes(blobs[e["url"]])

    def run_cli(self, *args, env=None):
        return subprocess.run([sys.executable, SCRIPT, *map(str, args)], env=env, capture_output=True, text=True,
                              timeout=300)

    def closed_env(self, proxy):
        """Every way out goes to `proxy`, a tripwire that records requests; only localhost is direct."""
        env = {k: v for k, v in os.environ.items()
               if not k.lower().startswith(("npm_config_", "pip_")) and not k.lower().endswith("_proxy")}
        for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env[name] = proxy
        env.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1", HOME=str(self.tmp / "home"),
                   npm_config_userconfig=str(self.tmp / "no-npmrc"), npm_config_globalconfig=str(self.tmp / "no-npmrc-g"),
                   PIP_INDEX_URL=proxy + "/simple/", PIP_EXTRA_INDEX_URL=proxy + "/extra/", PIP_FIND_LINKS=proxy + "/links/")
        return env


class PlanTest(Base):
    def test_npm_lock(self):
        data = tgz("@s/b")
        lock = self.npm_project({"node_modules/@s/b": npm_entry("@s/b", data, optional=True, os=["win32"], cpu=["x64"]),
                                 "node_modules/a/node_modules/@s/b": npm_entry("@s/b", data, optional=True),
                                 "node_modules/a": npm_entry("a", tgz("a")),
                                 "node_modules/a/node_modules/c": {"version": "1.0.0", "inBundle": True}})
        found = pk.plan([lock])
        self.assertEqual([e["name"] for e in found], ["@s/b", "a"])
        self.assertRegex(found[0]["filename"], r"^s__b-1\.0\.0\.[0-9a-f]{16}\.tgz$")
        self.assertEqual((found[1]["url"], found[1]["hashes"]),
                         (pk.NPM_REGISTRY + "a/-/a-1.0.0.tgz", [integrity(tgz("a"))]))

    def test_pip_requirements(self):
        req = self.write("r.txt", "# generated\n--index-url https://pypi.org/simple\n--require-hashes\n"
                         f"pkg-a[x,y]==1.0 ; python_version >= '3' \\\n    --hash=sha256:{'a' * 64} \\\n"
                         f"    --hash sha256:{'b' * 64}\n    # via x\n" + requirement("pkg_b", b"b"))
        found = pk.plan([req])
        self.assertEqual([(e["name"], e["version"], e["marker"]) for e in found],
                         [("pkg-a", "1.0", "python_version >= '3'"), ("pkg_b", "1.0.0", None)])
        self.assertEqual(found[0]["hashes"], ["sha256:" + "a" * 64, "sha256:" + "b" * 64])

    def test_names_do_not_collide_as_files(self):
        lock = self.npm_project({"node_modules/@s/b": npm_entry("@s/b", b"1"),
                                 "node_modules/s__b": npm_entry("s__b", b"2")})
        self.assertEqual(len({e["filename"] for e in pk.plan([lock])}), 2)


class RefusalTest(Base):
    def assert_refused(self, call, *words):
        with self.assertRaises(pk.Refusal) as c:
            call()
        for word in words:
            self.assertIn(word, str(c.exception))

    def refused_npm(self, key, entry, *words):
        lock = self.npm_project({key: entry})
        self.assert_refused(lambda: pk.read_lock(lock), *words)

    def test_missing_npm_integrity(self):
        self.refused_npm("node_modules/a", {"version": "1.0.0", "resolved": pk.NPM_REGISTRY + "a/-/a-1.0.0.tgz"},
                         "a has no sha512", "regenerate")
        self.refused_npm("node_modules/a", {"version": "1.0.0", "resolved": pk.NPM_REGISTRY + "a/-/a-1.0.0.tgz",
                                            "integrity": "sha1-abc="}, "a has no sha512")

    def test_missing_resolved(self):
        self.refused_npm("node_modules/a", {"version": "1.0.0", "integrity": integrity(b"")}, "a has no `resolved`")

    def test_other_sources(self):
        for url in ("https://registry.example.com/a/-/a-1.0.0.tgz", "git+ssh://git@github.com/o/a.git#abc",
                    "file:../a", "https://registry.npmjs.org/../-/a.tgz"):
            with self.subTest(url=url):
                self.refused_npm("node_modules/a", {"version": "1.0.0", "resolved": url, "integrity": integrity(b"")},
                                 "a comes from", "public registry")

    def test_link_and_workspace_entries(self):
        self.refused_npm("node_modules/a", {"resolved": "packages/a", "link": True}, "node_modules/a", "published")
        self.refused_npm("packages/a", {"version": "1.0.0"}, "packages/a")

    def test_path_traversal_in_names(self):
        for key, more in (("node_modules/../../x", {}), ("node_modules/a", {"name": "../../x"}),
                          ("node_modules/@s/..", {})):
            with self.subTest(key=key):
                self.refused_npm(key, {**npm_entry("a", b""), **more}, "not a package")
        self.assert_refused(lambda: pk.read_lock(self.write("r.txt", requirement("../x", b""))), "../x")

    def test_one_url_with_two_integrities(self):
        lock = self.npm_project({"node_modules/a": npm_entry("a", b"1"),
                                 "node_modules/b/node_modules/a": npm_entry("a", b"2")})
        out = self.tmp / "out"
        with mock.patch.object(pk, "_fetch", side_effect=AssertionError("downloaded")):
            for call in (lambda: pk.plan([lock]), lambda: pk.collect(out, [lock]),
                         lambda: pk.npm_ci(str(self.mirror), self.tmp / "app")):
                self.assert_refused(call, "node_modules/a and node_modules/b/node_modules/a", "integrity")
        self.assertFalse(out.exists())

    def test_one_url_with_one_integrity(self):
        lock = self.npm_project({"node_modules/a": npm_entry("a", b"1"),
                                 "node_modules/b/node_modules/a": npm_entry("a", b"1")})
        self.assertEqual(len(pk.plan([lock])), 1)

    def test_old_lockfile(self):
        self.assert_refused(lambda: pk.read_lock(self.write("l.json", '{"lockfileVersion": 1}')), "lockfileVersion")

    def test_pip_missing_hash(self):
        self.assert_refused(lambda: pk.read_lock(self.write("r.txt", "pkg==1.0\n")), "pkg has no `--hash", "regenerate")

    def test_pip_other_sources_and_options(self):
        for line in ("pkg @ https://example.com/pkg-1.0-py3-none-any.whl", "git+https://example.com/pkg.git",
                     "./pkg", "-e .", "pkg>=1.0", "pkg==1.*", "-r other.txt", "--find-links /x",
                     "--extra-index-url https://example.com/simple", "pkg===1.0", "pkg==${V}"):
            with self.subTest(line=line):
                req = self.write("r.txt", f"{line} --hash=sha256:{'a' * 64}\n")
                self.assert_refused(lambda: pk.read_lock(req))

    def test_missing_file_names_the_package_and_installs_nothing(self):
        self.npm_project({"node_modules/a": npm_entry("a", tgz("a"))}, {"a": "1.0.0"})
        with mock.patch.object(pk.shutil, "which", return_value="/not/run"):
            self.assert_refused(lambda: pk.npm_ci(str(self.mirror), self.tmp / "app"), "a@1.0.0", "missing", "collect")
        req = self.write("r.txt", requirement("pkg", b"x"))
        self.assert_refused(lambda: pk.pip_install(str(self.mirror), req), "pkg==1.0.0", "no wheel", "collect")

    def test_tampered_bytes(self):
        data = tgz("a")
        lock = self.npm_project({"node_modules/a": npm_entry("a", data)}, {"a": "1.0.0"})
        self.fill_mirror(lock, {pk.NPM_REGISTRY + "a/-/a-1.0.0.tgz": data[:-1] + bytes([data[-1] ^ 1])})
        with mock.patch.object(pk.shutil, "which", return_value="/not/run"), \
                mock.patch.object(pk.subprocess, "run", side_effect=AssertionError("npm was started")):
            self.assert_refused(lambda: pk.npm_ci(str(self.mirror), self.tmp / "app"), "a@1.0.0", "sha512")
        name, data = wheel("pkg")
        (self.mirror / name).write_bytes(data + b"x")
        req = self.write("r.txt", requirement("pkg", data))
        with mock.patch.object(pk.subprocess, "run", side_effect=AssertionError("pip was started")):
            self.assert_refused(lambda: pk.pip_install(str(self.mirror), req), "pkg==1.0.0", "does not match")

    def test_collect_writes_nothing_when_one_file_is_wrong(self):
        lock = self.npm_project({"node_modules/a": npm_entry("a", tgz("a")), "node_modules/b": npm_entry("b", tgz("b"))})
        out = self.tmp / "out"
        with mock.patch.object(pk, "_fetch", lambda url: tgz("a")):
            self.assert_refused(lambda: pk.collect(out, [lock]), "b@1.0.0", "sha512")
        self.assertFalse(out.exists())

    def test_collect_checks_the_hash_of_what_pip_downloaded(self):
        name, data = wheel("pkg")
        req = self.write("r.txt", requirement("pkg", data))
        out = self.tmp / "out"

        def pip(command, **kwargs):
            into = Path(command[command.index("--dest") + 1])
            into.mkdir(parents=True)
            (into / name).write_bytes(data + b"x")
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(pk.subprocess, "run", pip):
            self.assert_refused(lambda: pk.collect(out, [req], ["manylinux_2_28_x86_64"], PYVER),
                                name, "does not match any hash")
        self.assertFalse(out.exists())

    def test_collect_needs_the_pip_target(self):
        req = self.write("r.txt", requirement("pkg", b"x"))
        self.assert_refused(lambda: pk.collect(self.tmp / "out", [req]), "--platform", "--python-version")

    def test_main_prints_one_message_and_exits_1(self):
        req = self.write("r.txt", "pkg==1.0\n")
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(pk.main(["plan", str(req)]), 1)
        self.assertEqual(err.getvalue().count("\n"), 1)
        self.assertIn("refused: ", err.getvalue())


class CollectTest(Base):
    def test_npm(self):
        data = tgz("@s/b")
        lock = self.npm_project({"node_modules/@s/b": npm_entry("@s/b", data)})
        out = self.tmp / "out"
        with mock.patch.object(pk, "_fetch", lambda url: data):
            self.assertEqual(pk.collect(out, [lock]), 1)
        name = pk.plan([lock])[0]["filename"]
        self.assertEqual((out / name).read_bytes(), data)
        self.assertEqual((out / "SHA256SUMS").read_text(), f"{hashlib.sha256(data).hexdigest()}  {name}\n")

    @unittest.skipUnless(find_spec("pip"), "pip is not installed")
    def test_pip_from_a_local_index(self):
        name, data = wheel("pkg")
        (self.tmp / "simple/pkg").mkdir(parents=True)
        (self.tmp / "simple/pkg" / name).write_bytes(data)
        self.write("simple/pkg/index.html", f'<a href="{name}">{name}</a>')
        req = self.write("r.txt", requirement("pkg", data))
        out = self.tmp / "out"
        with mock.patch.object(pk, "PIP_INDEX", (self.tmp / "simple").as_uri() + "/"), \
                mock.patch.object(pk.subprocess, "run", partial(quiet_run, subprocess.run)):
            self.assertEqual(pk.collect(out, [req], ["manylinux_2_28_x86_64"], PYVER), 1)
        self.assertEqual((out / name).read_bytes(), data)


class ReleaseSourceTest(Base):
    @contextlib.contextmanager
    def api(self, answer):
        """`release:` sources talk to a localhost server; yields the requests it saw."""
        with serve(answer) as (url, seen), mock.patch("botvaerk_forge.github.HttpApi", partial(HttpApi, base=url)), \
                mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            yield seen

    def test_no_token_sends_no_authorization(self):
        with serve(lambda h: (200, {}, b"{}")) as (url, seen), \
                mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            for token in (None, ""):
                api = HttpApi(token, "o/r", base=url)
                api.request("GET", "/x")
                api.download("/y")
        self.assertEqual([path for path, _ in seen], ["/x", "/y"] * 2)
        for path, headers in seen:
            self.assertNotIn("Authorization", headers, path)

    def test_assets_starting_with_a_dot_are_skipped(self):
        def answer(h):
            if h.path == "/repos/o/r/releases/tags/v1":
                return 200, {}, b'{"id": 9}'
            if h.path.startswith("/repos/o/r/releases/9/assets?"):
                return 200, {}, b'[{"id": 1, "name": ".hidden"}, {"id": 2, "name": "shown"}]'
            return 200, {}, b"bytes"

        with self.api(answer) as seen:
            found = pk._open_source("release:o/r@v1", lambda n: True, self.tmp)
        self.assertEqual(list(found), ["shown"])
        self.assertNotIn("/repos/o/r/releases/assets/1", [path for path, _ in seen])

    def test_unsafe_names_are_refused_before_any_request(self):
        sources = ["release:./r@v1", "release:../r@v1", "release:o/.@v1", "release:o/..@v1"]
        sources += [f"release:o/r@{tag}" for tag in (".", "..", "a/../b", "a/./b", "/a", "a/", "a//b",
                                                     "a b", "a?b", "a#b", "a%2e", "a\\b", "a:b")]
        with self.api(lambda h: (404, {}, b"{}")) as seen:
            for source in sources:
                with self.subTest(source=source):
                    with self.assertRaises(pk.Refusal) as c:
                        pk._open_source(source, bool, self.tmp)
                    self.assertIn("not a valid owner, repo or tag", str(c.exception))
        self.assertEqual(seen, [])

    def test_tag_with_slashes_at_and_plus(self):
        with self.api(lambda h: (404, {}, b"{}")) as seen:
            with self.assertRaises(pk.Refusal):
                pk._open_source("release:o/r@mirror/Org__name@1a2f925+int8", bool, self.tmp)
        self.assertEqual([path for path, _ in seen],
                         ["/repos/o/r/releases/tags/mirror/Org__name%401a2f925%2Bint8"])

    def test_release_by_tag_is_safe_on_its_own(self):
        api = mock.Mock(repo="o/r")
        forge = GitHubForge(api=api)
        for tag in ("", ".", "..", "a/../b", "a/./b", "/a", "a/", "a//b"):
            with self.subTest(tag=tag), self.assertRaises(ForgeError):
                forge.release_by_tag(tag)
        api.get.assert_not_called()
        forge.release_by_tag("a b/c?d#e")
        api.get.assert_called_once_with("/repos/o/r/releases/tags/a%20b/c%3Fd%23e")

    def test_assets_by_tag_paged_and_the_token_stays_on_the_api_host(self):
        wanted = [{"id": 500, "name": "pkg-1.0.0-py3-none-any.whl"}, {"id": 501, "name": "other-1.0-py3-none-any.whl"}]
        pages = [[{"id": i, "name": f"f{i}"} for i in range(100)], wanted]

        with serve(lambda h: (200, {}, b"bytes")) as (cdn, cdn_seen):
            def api(h):
                if h.path == "/repos/o/r/releases/tags/pk/v1":
                    return 200, {}, b'{"id": 9}'
                if h.path.startswith("/repos/o/r/releases/9/assets?per_page=100&page="):
                    return 200, {}, json.dumps(pages[int(h.path[-1]) - 1]).encode()
                if h.path == "/repos/o/r/releases/assets/500" and h.headers["Accept"] == "application/octet-stream":
                    return 302, {"Location": cdn + "/signed"}, b""
                return 404, {}, b"{}"

            with serve(api) as (url, seen), mock.patch("botvaerk_forge.github.HttpApi", partial(HttpApi, base=url)), \
                    mock.patch.dict(os.environ, {"GH_TOKEN": "t0ken", "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
                found = pk._open_source("release:o/r@pk/v1", lambda n: n.startswith("pkg-"), self.tmp)
        self.assertEqual({n: p.read_bytes() for n, p in found.items()}, {"pkg-1.0.0-py3-none-any.whl": b"bytes"})
        self.assertEqual(seen[0][1]["Authorization"], "Bearer t0ken")
        self.assertNotIn("Authorization", cdn_seen[0][1])

    def test_unknown_tag(self):
        with serve(lambda h: (404, {}, b"{}")) as (url, _), mock.patch("botvaerk_forge.github.HttpApi", partial(HttpApi, base=url)), \
                mock.patch.dict(os.environ, {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}):
            with self.assertRaises(pk.Refusal) as c:
                pk._open_source("release:o/r@nope", bool, self.tmp)
        self.assertIn("'nope' of o/r", str(c.exception))

    def test_malformed_source(self):
        with self.assertRaises(pk.Refusal):
            pk._open_source("release:o@t", bool, self.tmp)


@unittest.skipUnless(shutil.which("npm"), "npm is not on PATH")
class NpmCiEndToEndTest(Base):
    def project(self):
        specs = {"bvfix-alpha": {}, "@bvfix/beta": {}, "bvfix-here": {"os": [NODE_OS]}, "bvfix-elsewhere": {"os": ["aix"]}}
        packages, blobs, deps, optional = {}, {}, {}, {}
        for name, only in specs.items():
            data = tgz(name, extra={**only, "scripts": {"postinstall": "node -e \"require('fs').writeFileSync('ran','')\""}})
            entry = npm_entry(name, data, hasInstallScript=True, **only, **({"optional": True} if only else {}))
            packages[f"node_modules/{name}"], blobs[entry["resolved"]] = entry, data
            (optional if only else deps)[name] = "1.0.0"
        lock = self.npm_project(packages, deps, optionalDependencies=optional)
        self.fill_mirror(lock, blobs)

    def npm_ci(self):
        with serve(lambda h: (502, {}, b"")) as (proxy, seen):
            result = self.run_cli("npm-ci", "--from", self.mirror, "--dir", self.tmp / "app", env=self.closed_env(proxy))
        return result, seen

    def test_installs_without_a_registry(self):
        self.project()
        result, seen = self.npm_ci()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(seen, [])
        modules = self.tmp / "app/node_modules"
        for name in ("bvfix-alpha", "@bvfix/beta", "bvfix-here"):
            self.assertTrue((modules / name / "index.js").is_file(), name)
        self.assertFalse((modules / "bvfix-elsewhere").exists())
        self.assertFalse((modules / "bvfix-alpha/ran").exists(), "install scripts must not run")

    def test_a_tampered_file_leaves_the_project_untouched(self):
        self.project()
        next(self.mirror.glob("bvfix-alpha-*")).write_bytes(tgz("bvfix-alpha", "6.6.6"))
        result, seen = self.npm_ci()
        self.assertEqual(result.returncode, 1)
        self.assertIn("refused: bvfix-alpha@1.0.0", result.stderr)
        self.assertEqual((seen, (self.tmp / "app/node_modules").exists()), ([], False))


@unittest.skipUnless(find_spec("pip"), "pip is not installed")
class PipInstallEndToEndTest(Base):
    def project(self):
        lines = []
        for name in ("bvfix_one", "bvfix_two"):
            filename, data = wheel(name)
            (self.mirror / filename).write_bytes(data)
            lines.append(requirement(name.replace("_", "-"), data))
        return self.write("r.txt", "".join(lines))

    def pip_install(self, req):
        with serve(lambda h: (502, {}, b"")) as (proxy, seen):
            result = self.run_cli("pip-install", "--from", self.mirror, "-r", req, "--", "--target", self.tmp / "site",
                                  env=self.closed_env(proxy))
        return result, seen

    def test_installs_without_an_index(self):
        result, seen = self.pip_install(self.project())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(seen, [])
        for name in ("bvfix_one", "bvfix_two"):
            self.assertTrue((self.tmp / "site" / name / "__init__.py").is_file(), name)

    def test_a_tampered_file_installs_nothing(self):
        req = self.project()
        (self.mirror / "bvfix_two-1.0.0-py3-none-any.whl").write_bytes(wheel("bvfix_two", "1.0.0")[1] + b"x")
        result, seen = self.pip_install(req)
        self.assertEqual(result.returncode, 1)
        self.assertIn("refused: bvfix-two==1.0.0", result.stderr)
        self.assertEqual((seen, (self.tmp / "site").exists()), ([], False))


if __name__ == "__main__":
    unittest.main()
