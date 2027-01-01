"""Tests for ../cloud-setup.sh: real pushes to a local bare remote with isolated git config and a stubbed `gh`.
Run: python3 test_cloud_setup.py. All data is invented; secrets are put together at run time."""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOKS = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HOOKS)
DOC = os.path.join(PLUGIN, "..", "..", "docs", "branch-policy-setup.md")
LIST = ".botvaerk/root-files.json"
BRANCH = "claude/fix-1-x"
SECRET = "pass" + 'word = "' + "Zq7" + 'mvT2rLw9"'
PUSH = f"git push -q origin {BRANCH}"


def read(path):
    with open(path) as f:
        return f.read()


def script(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write("#!/bin/sh\n" + text + "\n")
    os.chmod(path, 0o755)


@unittest.skipIf(os.name == "nt" or not shutil.which("bash"), "cloud machines are Linux")
class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = os.path.realpath(tmp.name)
        self.root = os.path.join(self.tmp, "installed")
        self.hooks = os.path.join(self.root, "hooks")
        self.system = os.path.join(self.tmp, "system.gitconfig")
        self.trace = os.path.join(self.tmp, "trace")
        self.remote = os.path.join(self.tmp, "remote.git")
        bin_dir = os.path.join(self.tmp, "bin")
        script(os.path.join(bin_dir, "gh"), "exit 1")
        script(os.path.join(bin_dir, "gitleaks"), "echo '[]'")  # finds nothing; CI has none, and that warns
        # nothing of this machine's git setup: no GIT_* variable, and both config files are our own
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "BOTVAERK_", "CLAUDE_"))}
        self.env.update(GIT_CONFIG_SYSTEM=self.system, GIT_CONFIG_GLOBAL=os.path.join(self.tmp, "global.gitconfig"),
                        BOTVAERK_GUARD_DIR=self.root,
                        BOTVAERK_GUARD_UPSTREAM=os.path.join(self.tmp, "no-upstream"), HOME=self.tmp, XDG_CONFIG_HOME=os.path.join(self.tmp, "xdg"),
                        GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
                        GIT_COMMITTER_EMAIL="t@t", PATH=bin_dir + os.pathsep + os.environ["PATH"], TRACE=self.trace)
        with open(self.env["GIT_CONFIG_GLOBAL"], "w") as f:
            f.write("[init]\n\tdefaultBranch = main\n[gc]\n\tauto = 0\n[maintenance]\n\tauto = false\n"
                    "[receive]\n\tautogc = false\n")

    def run_in(self, cwd, cmd, **env):
        return subprocess.run(["bash", "-c", cmd], cwd=cwd, env=dict(self.env, **env), capture_output=True, text=True,
                              timeout=120)

    def ok(self, cwd, cmd):
        r = self.run_in(cwd, cmd)
        self.assertEqual(r.returncode, 0, f"{cmd}: {r.stdout}{r.stderr}")
        return r

    def setup_guard(self, code=0, plugin=PLUGIN):
        r = self.run_in(self.tmp, f"bash '{plugin}/cloud-setup.sh'")
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def write(self, repo, path, text="x\n"):
        full = os.path.join(repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def commit(self, repo, path, text="x\n"):
        self.write(repo, path, text)
        self.ok(repo, f"git add '{path}' && git commit -q -m c")

    def clone(self, opted_in=True, name="repo"):
        """A new bare remote with one commit, cloned, on a work branch."""
        seed = os.path.join(self.tmp, "seed")
        self.ok(self.tmp, f"git init -q --bare '{self.remote}' && git init -q '{seed}'")
        if opted_in:
            self.write(seed, LIST, json.dumps({"allow": [".botvaerk", "README.md", "src"]}))
        self.write(seed, "README.md")
        self.ok(seed, f"git add . && git commit -q -m init && git push -q --no-verify '{self.remote}' main")
        repo = os.path.join(self.tmp, name)
        self.ok(self.tmp, f"git clone -q '{self.remote}' '{repo}' && git -C '{repo}' switch -q -c {BRANCH}")
        return repo

    def own_hook(self, repo, name, code=0):
        script(os.path.join(repo, ".git", "hooks", name), f'echo "{name} $*" >>"$TRACE"\nexit {code}')

    def traced(self):
        if not os.path.exists(self.trace):
            return []
        with open(self.trace) as f:
            return [line.split()[0] for line in f]

    def refs(self):
        return self.ok(self.remote, "git for-each-ref").stdout

    def refused(self, repo, why, cmd=PUSH, **env):
        before = self.refs()
        r = self.run_in(repo, cmd, **env)
        self.assertNotEqual(r.returncode, 0, r.stderr)
        self.assertIn("Blocked by botvaerk-guard", r.stderr)
        self.assertIn(why, r.stderr)
        self.assertEqual(self.refs(), before)
        return r

    def sent(self, repo, cmd=PUSH, **env):
        before = self.refs()
        r = self.run_in(repo, cmd, **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.refs(), before)


class Guarded(Base):
    def test_repo_cloned_after_setup_is_guarded(self):
        self.setup_guard()
        repo = self.clone()
        self.commit(repo, "src/a", "fine\n")
        self.sent(repo)
        self.commit(repo, "src/b", SECRET + "\n")
        r = self.refused(repo, "assigned-secret")
        self.assertNotIn("mvT2", r.stderr)
        self.refused(repo, "never push to 'main'", "git push -q origin HEAD:main")

    def test_opted_out_repo_is_pushed_as_before(self):
        self.setup_guard()
        repo = self.clone(opted_in=False)
        self.commit(repo, "stray", SECRET + "\n")
        self.sent(repo)

    def test_the_repos_own_pre_push_runs_after_the_guard_and_can_refuse(self):
        self.setup_guard()
        repo = self.clone()
        script(os.path.join(repo, ".git", "hooks", "pre-push"), 'echo "pre-push $*" >>"$TRACE"\ncat >>"$TRACE"')
        self.commit(repo, "src/a")
        self.sent(repo)
        seen = read(self.trace)
        self.assertIn(f"pre-push origin {self.remote}", seen)
        self.assertIn(f"refs/heads/{BRANCH}", seen)
        os.remove(self.trace)
        self.commit(repo, "stray")
        self.refused(repo, "stray")
        self.assertEqual(self.traced(), [])
        self.ok(repo, "git reset -q --hard HEAD~1")
        self.commit(repo, "src/b")
        self.own_hook(repo, "pre-push", code=1)
        before = self.refs()
        self.assertNotEqual(self.run_in(repo, PUSH).returncode, 0)
        self.assertEqual(self.refs(), before)

    def test_the_plugins_hook_is_not_run_twice_and_pre_push_local_still_runs(self):
        repo = self.clone()
        self.own_hook(repo, "pre-push")
        self.ok(repo, f"{sys.executable} -c 'import sys; sys.path.insert(0, \"{HOOKS}\"); import install; "
                      f"sys.exit(bool(install.ensure(\".\")))'")
        self.setup_guard()
        # a plugin copy that would show itself if it ran
        with open(os.path.join(repo, ".git", "hooks", "pre-push.botvaerk.py"), "w") as f:
            f.write("raise SystemExit('the plugin copy ran')\n")
        self.commit(repo, "src/a")
        self.sent(repo)
        self.assertEqual(self.traced(), ["pre-push"])

    def test_plugin_install_leaves_the_machine_hooks_alone(self):
        self.setup_guard()
        repo = self.clone()
        before = {n: read(os.path.join(self.hooks, n)) for n in os.listdir(self.hooks)}
        ensure = (f"{sys.executable} -c 'import sys; sys.path.insert(0, \"{HOOKS}\"); import install; "
                  f"why = install.ensure(\".\"); print(why); sys.exit(bool(why))'")
        self.ok(repo, ensure)
        self.assertEqual({n: read(os.path.join(self.hooks, n)) for n in os.listdir(self.hooks)}, before)
        self.assertFalse(os.path.exists(os.path.join(repo, ".git", "hooks", "pre-push")))
        os.remove(os.path.join(self.hooks, "pre-push"))
        r = self.run_in(repo, ensure)
        self.assertEqual(r.returncode, 1)
        self.assertIn("run cloud-setup.sh again", r.stdout)

    def test_other_hooks_of_a_repo_keep_working(self):
        self.setup_guard()
        repo = self.clone()
        for name in ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-checkout"):
            self.own_hook(repo, name)
        self.commit(repo, "src/a")
        self.ok(repo, "git switch -q -c claude/fix-2-y")
        for name in ("pre-commit", "prepare-commit-msg", "commit-msg", "post-commit", "post-checkout"):
            self.assertIn(name, self.traced())
        self.own_hook(repo, "commit-msg", code=1)
        self.write(repo, "src/b")
        self.assertNotEqual(self.run_in(repo, "git add src/b && git commit -q -m c").returncode, 0)
        script(os.path.join(self.remote, "hooks", "pre-receive"), "echo no >&2; exit 1")
        self.assertNotEqual(self.run_in(repo, "git push -q origin claude/fix-2-y").returncode, 0)

    def test_worktree_runs_the_hooks_of_the_repo(self):
        self.setup_guard()
        repo = self.clone()
        self.own_hook(repo, "pre-commit")
        tree = os.path.join(self.tmp, "tree")
        self.ok(repo, f"git worktree add -q -b claude/fix-3-w '{tree}'")
        self.commit(tree, "src/a", SECRET + "\n")
        self.assertIn("pre-commit", self.traced())
        self.refused(tree, "assigned-secret", "git push -q origin claude/fix-3-w")

    def test_lfs_upload_still_happens(self):
        self.setup_guard()
        script(os.path.join(self.tmp, "bin", "git-lfs"), 'echo "lfs-$1" >>"$TRACE"')
        repo = self.clone()
        os.makedirs(os.path.join(repo, ".git", "lfs"))
        self.commit(repo, "src/a")
        self.sent(repo)
        self.assertIn("lfs-pre-push", self.traced())

    def test_running_again_updates_the_files(self):
        self.setup_guard()
        installed = os.path.join(self.root, "guard", "content_guard.py")
        with open(installed, "w") as f:
            f.write("old\n")
        self.setup_guard()
        self.assertEqual(read(installed), read(os.path.join(HOOKS, "content_guard.py")))
        repo = self.clone()
        self.commit(repo, "src/a")
        self.sent(repo)


class FailClosed(Base):
    def broken(self, opted_in=True):
        self.setup_guard()
        repo = self.clone(opted_in)
        self.commit(repo, "src/a")
        return repo

    def test_missing_guard_files(self):
        repo = self.broken()
        os.remove(os.path.join(self.root, "guard", "content_guard.py"))
        self.refused(repo, "not installed completely")

    def test_opted_in_only_on_the_default_branch(self):
        repo = self.broken()
        shutil.rmtree(os.path.join(self.root, "guard"))
        self.ok(repo, f"git rm -q {LIST}")
        self.refused(repo, "not installed completely")

    def only_on(self, ref):
        """A broken install, and the list on `ref` of the remote alone: the shell hook has to find it there."""
        repo = self.broken()
        shutil.rmtree(os.path.join(self.root, "guard"))
        self.ok(repo, f"git rm -q {LIST} && git commit -q -m c")
        sha = self.ok(repo, "git rev-parse origin/main").stdout.strip()
        self.ok(repo, "git remote set-head origin -d && git update-ref -d refs/remotes/origin/main")
        if ref == "HEAD":
            self.ok(repo, f"git update-ref refs/remotes/origin/trunk {sha} && git remote set-head origin trunk")
        else:
            self.ok(repo, f"git update-ref refs/remotes/origin/{ref} {sha}")
        self.refused(repo, "not installed completely")

    def test_opted_in_only_on_origin_main(self):
        self.only_on("main")

    def test_opted_in_only_on_origin_master(self):
        self.only_on("master")

    def test_opted_in_only_on_origin_head(self):
        self.only_on("HEAD")

    def test_guard_that_crashes(self):
        repo = self.broken()
        with open(os.path.join(self.root, "guard", "prepush.py"), "w") as f:
            f.write("raise RuntimeError\n")
        self.refused(repo, "did not pass")

    def test_python_missing(self):
        repo = self.broken()
        few = os.path.join(self.tmp, "few")
        os.makedirs(few)
        for tool in ("bash", "git", "dirname", "sed", "mktemp", "cat", "rm"):
            os.symlink(shutil.which(tool), os.path.join(few, tool))
        self.refused(repo, "python3 not found", PATH=few)

    def test_broken_install_leaves_other_repos_alone(self):
        repo = self.broken(opted_in=False)
        shutil.rmtree(os.path.join(self.root, "guard"))
        self.own_hook(repo, "pre-push")
        self.sent(repo)
        self.assertEqual(self.traced(), ["pre-push"])

    def test_installer_that_fails_partway_refuses(self):
        self.setup_guard()
        plugin = os.path.join(self.tmp, "plugin")
        shutil.copytree(PLUGIN, plugin)
        os.remove(os.path.join(plugin, "hooks", "content_guard.py"))
        self.assertIn("BROKEN INSTALL", self.setup_guard(3, plugin).stderr)
        repo = self.clone()
        self.commit(repo, "src/a")
        self.refused(repo, "not installed completely")

    def test_a_host_file_that_does_not_load_is_reported(self):
        plugin = os.path.join(self.tmp, "plugin")
        shutil.copytree(PLUGIN, plugin)
        with open(os.path.join(plugin, "hooks", "forge_github.py"), "w") as f:
            f.write("(\n")
        self.setup_guard(3, plugin)

    def test_guard_that_does_not_load_is_reported(self):
        plugin = os.path.join(self.tmp, "plugin")
        shutil.copytree(PLUGIN, plugin)
        with open(os.path.join(plugin, "hooks", "content_guard.py"), "w") as f:
            f.write("(\n")
        self.setup_guard(3, plugin)

    def test_nothing_installed_is_exit_1(self):
        self.env["GIT_CONFIG_SYSTEM"] = os.path.join(self.tmp, "no", "such", "config")
        self.assertIn("NOT INSTALLED", self.setup_guard(1).stderr)

    def test_an_override_of_the_setting_is_exit_1(self):
        self.ok(self.tmp, "git config --global core.hooksPath /elsewhere")
        self.assertIn("overrides", self.setup_guard(1).stderr)


class Source(Base):
    """A repo of our own that stands in for Botvaerk."""

    def source(self):
        source = os.path.join(self.tmp, "source")
        self.ok(self.tmp, f"git init -q '{source}'")
        shutil.copytree(PLUGIN, os.path.join(source, "plugins", "botvaerk-guard"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.ok(source, "git add plugins && git commit -q -m c")
        self.pin = self.head(source)
        return source

    def head(self, repo):
        return self.ok(repo, "git rev-parse HEAD").stdout.strip()

    def move_main(self, source, path="plugins/botvaerk-guard/hooks/content_guard.py"):
        with open(os.path.join(source, path), "a") as f:
            f.write("# newer\n")
        self.ok(source, f"git add '{path}' && git commit -q -m newer")
        return self.head(source)


class Pinned(Source):
    """cloud-setup.sh compares the commit it installs from with main."""

    def install(self, source, code=0):
        self.env["BOTVAERK_GUARD_UPSTREAM"] = f"file://{source}"
        return self.setup_guard(code, os.path.join(self.tmp, "opt", "plugins", "botvaerk-guard"))

    def checkout(self, source):
        opt = os.path.join(self.tmp, "opt")
        self.ok(self.tmp, f"git clone -q '{source}' '{opt}'")
        return opt

    def test_no_warning_while_main_has_the_same_guard(self):
        source = self.source()
        self.checkout(source)
        self.write(source, "README.md")
        self.ok(source, "git add README.md && git commit -q -m c")
        self.assertNotIn("warning", self.install(source).stderr)
        repo = self.clone()
        self.commit(repo, "src/a")
        self.assertNotIn("botvaerk-guard", self.run_in(repo, PUSH).stderr)

    def test_a_newer_guard_on_main_warns_without_changing_the_verdict(self):
        source = self.source()
        self.checkout(source)
        newest = self.move_main(source)
        log = self.install(source).stderr
        for sha in (self.pin, newest):
            self.assertIn(sha, log)
        repo = self.clone()
        for path, text, allowed in (("src/a", "fine\n", True), ("src/b", SECRET + "\n", False)):
            self.commit(repo, path, text)
            before = self.refs()
            r = self.run_in(repo, PUSH)
            self.assertEqual(r.returncode == 0, allowed, r.stderr)
            self.assertEqual(self.refs() != before, allowed)
            self.assertEqual(r.stderr.count("differs from the installed one"), 1, r.stderr)
            for sha in (self.pin, newest):
                self.assertIn(sha, r.stderr)

    def test_the_warning_is_not_shown_to_other_repos_and_goes_with_a_new_pin(self):
        source = self.source()
        opt = self.checkout(source)
        newest = self.move_main(source)
        self.install(source)
        repo = self.clone(opted_in=False)
        self.commit(repo, "src/a")
        self.assertNotIn("differs", self.run_in(repo, PUSH).stderr)
        self.ok(opt, f"git pull -q && git checkout -q {newest}")
        self.assertNotIn("differs", self.install(source).stderr)
        self.assertFalse(os.path.exists(os.path.join(self.root, "guard", "stale")))

    def test_an_unreachable_main_only_warns_in_the_log(self):
        self.checkout(self.source())
        self.assertIn("could not check", self.install(os.path.join(self.tmp, "nothing")).stderr)
        repo = self.clone()
        self.commit(repo, "src/a")
        self.sent(repo)

    def test_a_check_that_hangs_is_stopped(self):
        source = self.source()
        self.write(source, "plugins/botvaerk-guard/cloud-setup.sh",
                   read(os.path.join(PLUGIN, "cloud-setup.sh")).replace("timeout -k 5 30", "timeout -k 5 1"))
        self.ok(source, "git commit -q -a --allow-empty -m quick")
        self.checkout(source)
        script(os.path.join(self.tmp, "bin", "git"),
               f'case " $* " in *" fetch "*) exec sleep 100 ;; esac\nexec {shutil.which("git")} "$@"')
        self.assertIn("could not check", self.install(source).stderr)  # run_in gives up after 120 s


class SetupLines(Source):
    """The lines of the docs, with the pin, the folders and the address replaced."""

    pin = "0" * 40

    def lines(self, address, code=0, gitleaks="", limit=60, pin=None):
        with open(DOC, encoding="utf-8") as f:
            text = re.search(r"<!-- cloud-setup-lines -->\n```bash\n(.*?)```", f.read(), re.S).group(1)
        for old, new in (("'<40-hex commit sha>'", f"'{self.pin if pin is None else pin}'"),
                         ("/opt/botvaerk", os.path.join(self.tmp, "opt")),
                         ("https://github.com/duroflex/botvaerk", address),
                         ("/usr/local/lib/botvaerk-guard/hooks", self.hooks),
                         ("timeout -k 5 60", f"timeout -k 5 {limit}")):
            self.assertIn(old, text)
            text = text.replace(old, new)
        work = os.path.join(self.tmp, "work")
        self.write(work, "scripts/install_gitleaks.sh", f"echo gitleaks >>\"$TRACE\"\n{gitleaks}\nexit {code}\n")
        self.write(work, "setup.sh", text)
        return self.run_in(work, "bash setup.sh")

    def test_clone_then_update_keeps_the_first_lines_exit_code(self):
        source = self.source()
        for _ in range(2):
            r = self.lines(f"file://{source}")
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("botvaerk-guard: installed", r.stdout)
        self.assertEqual(self.lines(f"file://{source}", code=7).returncode, 7)
        self.assertEqual(self.traced(), ["gitleaks"] * 3)

    def not_installed(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("NOT installed", r.stderr)
        repo = self.clone()
        self.commit(repo, "src/a")
        self.refused(repo, "not installed")

    def test_the_pinned_commit_is_installed_not_main(self):
        source = self.source()
        self.move_main(source)
        r = self.lines(f"file://{source}")
        self.assertIn("botvaerk-guard: installed", r.stdout, r.stderr)
        self.assertEqual(self.head(os.path.join(self.tmp, "opt")), self.pin)
        self.assertNotIn("# newer", read(os.path.join(self.root, "guard", "content_guard.py")))

    def test_a_pin_that_is_no_commit_sha_runs_nothing(self):
        source = self.source()
        for pin in ("<40-hex commit sha>", "", "main", self.pin[:12], self.pin.upper()):
            with self.subTest(pin=pin):
                r = self.lines(f"file://{source}", pin=pin)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("NOT installed", r.stderr)
                self.assertFalse(os.path.exists(os.path.join(self.tmp, "opt")))
        self.not_installed(r)

    def test_a_fetched_commit_other_than_the_pin_is_not_run(self):
        source = self.source()
        self.move_main(source)
        # a server that answers with main, whatever is asked for
        script(os.path.join(self.tmp, "bin", "git"),
               f'case " $* " in *" fetch "*{self.pin}*) exec {shutil.which("git")} -C "$2" fetch -q '
               f"'file://{source}' main ;; esac\nexec {shutil.which('git')} \"$@\"")
        r = self.lines(f"file://{source}")
        self.assertNotEqual(self.head(os.path.join(self.tmp, "opt")), self.pin)
        os.remove(os.path.join(self.tmp, "bin", "git"))
        self.not_installed(r)

    def test_without_a_download_only_the_pinned_copy_is_run(self):
        source = self.source()
        self.assertEqual(self.lines(f"file://{source}").returncode, 0)
        gone = os.path.join(self.tmp, "nothing")
        self.assertIn("botvaerk-guard: installed", self.lines(gone).stdout)
        r = self.lines(gone, pin="1" * 40)
        self.assertIn("NOT installed", r.stderr)
        self.assertNotIn("botvaerk-guard: installed", r.stdout)

    def test_failed_clone_leaves_a_refusing_hook(self):
        r = self.lines(os.path.join(self.tmp, "nothing"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("NOT installed", r.stderr)
        repo = self.clone()
        self.commit(repo, "src/a")
        self.refused(repo, "not installed")

    def test_stopped_before_the_download_refuses(self):
        r = self.lines("unused", gitleaks="kill -9 $PPID")
        self.assertEqual(r.returncode, -9, r.stderr)
        repo = self.clone()
        self.commit(repo, "src/a")
        self.refused(repo, "not installed")

    def test_a_stopped_rerun_keeps_the_installed_guard(self):
        self.assertEqual(self.lines(f"file://{self.source()}").returncode, 0)
        self.assertEqual(self.lines("unused", gitleaks="kill -9 $PPID").returncode, -9)
        repo = self.clone()
        self.commit(repo, "src/a")
        self.sent(repo)

    def test_a_hook_left_half_written_is_written_again(self):
        self.write(self.hooks, "pre-push", "#!/bin/sh\n")  # stopped before chmod
        self.lines("unused", gitleaks="kill -9 $PPID")
        repo = self.clone()
        self.commit(repo, "src/a")
        self.refused(repo, "not installed")

    def test_a_download_that_hangs_is_stopped(self):
        script(os.path.join(self.tmp, "bin", "git"),
               f'case " $* " in *" fetch "*) exec sleep 100 ;; esac\nexec {shutil.which("git")} "$@"')
        r = self.lines("unused", limit=1)  # run_in gives up after 120 s
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("NOT installed", r.stderr)

    def test_no_hook_possible_fails_the_setup(self):
        self.env["GIT_CONFIG_SYSTEM"] = os.path.join(self.tmp, "no", "such", "config")
        self.assertEqual(self.lines(os.path.join(self.tmp, "nothing")).returncode, 1)


if __name__ == "__main__":
    unittest.main()
