"""Tests for content_guard.py: real pushes through the installed pre-push hook, with `gh` and ssh stubbed.
Run: python3 -m unittest test_content_guard

Every name, title and value here is invented. Values that look like a secret or personal data are put together at run
time, so this file passes the check it tests (test_the_plugins_own_files_are_clean).
"""
import ast
import base64
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HOOKS = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HOOKS)
import content_guard  # noqa: E402
import forge_github  # noqa: E402
import test_root_guard as root  # noqa: E402
from test_root_guard import BRANCH, commit, git, write  # noqa: E402

TOKEN = "gh" + "p_" + "a1B2" * 9
PEM = "-----BEGIN " + "PRIVATE KEY-----"
CPR = "010190" + "-" + "1234"
EMAIL = "someone@" + "postkasse.dk"
PHONE = "+45 " + "12 34 56 78"
DASHED = "sk-" + "ant-" + "a1B2-" * 6
BINARY = "\0 made up\n"  # only a public destination refuses it

TITLES = ["Zebra invoices vanish after the lunar export", "Teach the toaster to speak fluent Walrus",
          "Purple ledger rounding drifts on Tuesdays"]

GH = """#!/usr/bin/env python3
import json, os, re, sys
state = json.load(open(os.environ["GH_STATE"]))
path = sys.argv[-1]
with open(os.environ["GH_STATE"] + ".log", "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
m = re.fullmatch(r"repos/([^/]+/[^/?]+)(/issues\\?state=all&per_page=(\\d+)&page=(\\d+))?", path)
repo = state.get(m.group(1)) if m else None
if repo is None:
    sys.exit("not found")
if not m.group(2):
    print(json.dumps({"private": repo["private"], "visibility": "private" if repo["private"] else "public"}))
elif "answer" in repo:
    print(repo["answer"])
else:
    size, page = int(m.group(3)), int(m.group(4))
    print(json.dumps([{"title": t} for t in repo["titles"][(page - 1) * size:page * size]]))
"""

SSH = """#!/usr/bin/env python3
import os, shlex, sys
service, path = shlex.split(sys.argv[-1])
where = os.path.join(os.environ["SSH_ROOT"], path.strip("/").removesuffix(".git"))
os.execvp("git", ["git", service.removeprefix("git-"), where])
"""

# a stand-in gitleaks: logs each call with the files it was given and answers as gitleaks.json beside it says
GITLEAKS = """#!/usr/bin/env python3
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
options = args[args.index("--log-opts") + 1].split()
commits = [a for a in options if not a.startswith("-")]
read = lambda name: open(os.path.join(args[-1], name)).read()
with open(os.path.join(here, "gitleaks.log"), "a") as log:
    log.write(json.dumps({"args": args, "commits": commits, "config": read(".gitleaks.toml"),
                          "ignore": read(".gitleaksignore"), "folder": sorted(os.listdir(args[-1]))}) + "\\n")
try:
    with open(os.path.join(here, "gitleaks.json")) as f:
        answer = json.load(f)
except OSError:
    answer = {}
report = [x for x in answer.get("report", []) if x["Commit"] in commits]
sys.stderr.write(answer.get("stderr", ""))
sys.stdout.write(answer.get("stdout", json.dumps(report)))
sys.exit(answer.get("exit", 3 if report else 0))
"""

# a stand-in that reads the commits the way gitleaks does, with `git log`, and keeps what that printed
LOG_READER = """#!/usr/bin/env python3
import json, os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
options = args[args.index("--log-opts") + 1].split()
r = subprocess.run(["git", "-C", args[-1], "log", "-p", "-U0", *options], capture_output=True)
with open(os.path.join(here, "read.json"), "w") as f:
    json.dump({"exit": r.returncode, "log": r.stdout.decode(errors="replace"), "options": options,
               "env": sorted(k for k in os.environ if k.startswith(("GIT_", "GITLEAKS_")))}, f)
print("[]")
"""

# settings of a user that change what `git log -p` prints; gitleaks misreads the first and cannot read the next four
LOG_SETTINGS = (
    ("format.pretty", "format:commit %H%ndiff --git a/x b/x%nGIT binary patch%nliteral 5%n"),
    ("format.pretty", "oneline"), ("format.pretty", "raw"), ("log.abbrevCommit", "true"), ("log.date", "relative"),
    ("diff.orderFile", "/nowhere/order"), ("diff.noprefix", "true"), ("log.showRoot", "false"),
    ("notes.displayRef", "refs/notes/*"), ("i18n.logOutputEncoding", "UTF-16"))

ALLOW = {"allow": [".botvaerk", "README.md", "src", "scratch-notes.txt", ".gitleaks.toml", ".gitleaksignore",
                   ".gitattributes"]}


class Content(root.Base):
    config = ALLOW
    PUSH = f"git push origin {BRANCH}"

    def setUp(self):
        super().setUp()
        self.state = {"pub/app": {"private": False, "titles": []},
                      "me/own": {"private": True, "titles": []},
                      "acme/hidden": {"private": True, "titles": list(TITLES)}}
        self.save()
        self.stub("bin/gh", GH)
        self.stub("bin/ssh", SSH)
        self.stub("bin/gitleaks", GITLEAKS)  # never the one of the machine
        os.makedirs(os.path.join(self.tmp.name, "served", "pub"))
        os.makedirs(os.path.join(self.tmp.name, "served", "me"))
        os.symlink(self.remote, os.path.join(self.tmp.name, "served", "pub", "app"))
        os.symlink(self.remote, os.path.join(self.tmp.name, "served", "me", "own"))
        self.destination("pub/app")
        self.install()

    def stub(self, name, text):
        write(self.tmp.name, name, text)
        os.chmod(os.path.join(self.tmp.name, name), 0o755)

    def save(self):
        write(self.tmp.name, "gh.json", json.dumps(self.state))

    def env(self):
        # no config of the machine: a url rewrite there would send the pushes elsewhere
        env = {k: v for k, v in super().env().items() if not k.startswith("GIT_CONFIG")}
        env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        env.update(PATH=os.path.join(self.tmp.name, "bin") + os.pathsep + env["PATH"],
                   GH_STATE=os.path.join(self.tmp.name, "gh.json"), SSH_ROOT=os.path.join(self.tmp.name, "served"),
                   GIT_SSH_COMMAND=os.path.join(self.tmp.name, "bin", "ssh"), GIT_SSH_VARIANT="simple")
        return env

    def destination(self, repo):
        git(self.repo, "remote", "set-url", "origin", f"git@github.com:{repo}.git")

    def clone(self, name="hidden", repo="acme/hidden"):
        where = os.path.join(self.tmp.name, name)
        subprocess.run(["git", "init", "-q", where], check=True)
        git(where, "remote", "add", "origin", f"git@github.com:{repo}.git")
        return where

    def sources(self, data):
        write(self.tmp.name, "xdg/botvaerk-guard/private.json", data if isinstance(data, str) else json.dumps(data))

    def fresh(self):
        git(self.repo, "reset", "-q", "--hard", "main")

    def message(self, text, path="src/a"):
        write(self.repo, path, f"{os.urandom(6).hex()}\n")
        git(self.repo, "add", path)
        git(self.repo, "commit", "-q", "-m", text)

    def refused(self, *expected, cmd=None, hidden=()):
        before = self.remote_refs()
        r = self.sh(cmd or self.PUSH)
        self.assertIn("Blocked by botvaerk-guard", r.stderr, r.stderr)
        for text in expected:
            self.assertIn(text, r.stderr)
        for text in (*hidden, TOKEN, *TITLES):
            self.assertNotIn(text.lower(), (r.stdout + r.stderr).lower())
        self.assertEqual(self.remote_refs(), before)
        return r.stderr

    def passes(self, cmd=None):
        self.assertSent(cmd or self.PUSH)


class Leak(Content):
    """Scratch files at the repo root that list the titles of a private repo's issues."""

    def test_scratch_file_with_private_titles(self):
        self.clone()
        text = "open items:\n" + "".join(f"- #{n} {t.upper()}\n" for n, t in enumerate(TITLES, 1))
        commit(self.repo, "scratch-notes.txt", text=text)
        out = self.refused("private-title", "file scratch-notes.txt, line 2", "line 4")
        self.assertNotIn("zebra", out.lower())
        # deleting it in a later commit does not help
        git(self.repo, "rm", "-q", "scratch-notes.txt")
        git(self.repo, "commit", "-q", "-m", "tidy")
        self.refused("private-title")

    def test_an_unlisted_root_file_is_refused_too(self):
        self.clone()
        commit(self.repo, "other-scratch.txt", text=TITLES[0] + "\n")
        self.refused("repo root")

    def test_titles_are_never_written_to_disk(self):
        self.clone()
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.refused("private-title")
        for path in glob.glob(os.path.join(self.repo, ".git", "**"), recursive=True):
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    self.assertNotIn(b"Zebra", f.read(), path)


class Titles(Content):
    def test_where_and_how_a_title_is_found(self):
        self.clone()
        for label, make in (
            ("wrapped and punctuated", lambda: commit(self.repo, "src/a", text="see: zebra   invoices vanish,\nafter the\n> lunar export.\n")),
            ("commit message", lambda: self.message("notes\n\n" + TITLES[1])),
            ("file name", lambda: commit(self.repo, "src/zebra-invoices-vanish-after-the-lunar-export.md")),
            ("author", lambda: (commit(self.repo, "src/a", text="q\n"),
                                git(self.repo, "-c", f"user.name={TITLES[1]}", "commit", "-q", "--amend", "--no-edit", "--reset-author"))),
        ):
            with self.subTest(label):
                self.fresh()
                make()
                env = {"author": "author line", "file name": "in its name", "commit message": "commit message"}
                out = self.refused("private-title", env.get(label, "file src/a"))
                self.assertNotIn("zebra-invoices", out)

    def test_ref_name_and_tag_message(self):
        self.clone()
        self.refused("new ref number 1", cmd="git push origin HEAD:claude/fix-2-purple-ledger-rounding-drifts-on-tuesdays",
                     hidden=("purple-ledger",))
        git(self.repo, "tag", "-a", "-m", TITLES[2], "v1", "main")
        self.refused("private-title", "tag message", cmd="git push origin v1")

    def test_merge_resolution(self):
        self.clone()
        git(self.repo, "switch", "-q", "-c", "side", "main")
        commit(self.repo, "src/side")
        git(self.repo, "switch", "-q", BRANCH)
        commit(self.repo, "src/a")
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.refused("private-title", "file src/a, line 1")

    def test_a_private_destination_may_carry_them_an_unknown_one_may_not(self):
        self.clone()
        commit(self.repo, "src/a", text=f"{TITLES[0]}\n")
        self.refused("private-title", cmd=f"git push {self.remote} HEAD:claude/fix-3-z")
        self.destination("me/own")
        self.passes()

    def test_failed_visibility_lookup_of_the_destination_means_public(self):
        del self.state["me/own"]
        self.save()
        self.destination("me/own")
        commit(self.repo, "src/a", text=BINARY)
        self.refused("binary")

    def test_generic_and_short_titles_are_ignored(self):
        self.clone()
        self.state["acme/hidden"]["titles"] = ["Update the docs", "Fix bug", "Walrus toaster", "chore: update version"]
        self.save()
        commit(self.repo, "src/a", text="Update the docs\nFix bug\nwalrus toaster\nchore: update version\n")
        self.passes()

    def test_a_title_the_public_destination_already_has_passes(self):
        self.clone()
        self.state["pub/app"]["titles"] = [TITLES[0]]
        self.save()
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.passes()

    def test_old_content_is_not_judged_again(self):
        self.clone()
        commit(self.repo, "src/a", text=TITLES[0] + "\none\n")
        subprocess.run(["git", "-C", self.repo, "push", "-q", "--no-verify", "origin", BRANCH], check=True, env=self.env())
        commit(self.repo, "src/a", text=TITLES[0] + "\none\ntwo\n")
        git(self.repo, "mv", "src/a", "src/b")
        git(self.repo, "commit", "-q", "-m", "rename")
        self.passes()

    def test_every_page_is_read(self):
        self.clone()
        self.state["acme/hidden"]["titles"] = [f"Filler entry number {n} of the list" for n in range(150)] + [TITLES[0]]
        self.save()
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.refused("private-title")

    def test_configured_repos(self):
        self.sources({"private_repos": ["acme/hidden"]})
        commit(self.repo, "src/a", text=f"one\n{TITLES[0]}\n")
        self.refused("private-title", "line 2")

    def test_public_clones_are_not_sources(self):
        self.clone(repo="pub/lib")
        self.state["pub/lib"] = {"private": False, "titles": [TITLES[0]]}
        self.save()
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.passes()

    def test_clones_beside_a_worktree_and_the_session_folder(self):
        self.clone()
        wt = os.path.join(self.tmp.name, "deeper", "wt")
        git(self.repo, "worktree", "add", "-q", wt, "-b", "claude/fix-4-w")
        commit(wt, "src/a", text=TITLES[0] + "\n")
        self.refused("private-title", cmd=f"cd {wt} && git push origin HEAD")


class Data(Content):
    def test_secrets_are_refused_everywhere(self):
        self.destination("me/own")
        for rule, text in (("token", TOKEN), ("private-key", PEM),
                           ("assigned-secret", "pass" + 'word = "hunter2-' + 'Kd93"'),
                           ("assigned-secret", "DB_PASS" + "WORD=hunter2Kd93xq"),
                           ("token", "aws_secret_" + "access_key = " + "aB3/dE5+" * 5),
                           ("url-password", "postgres://admin:" + "s3cretpw" + "@db.internal/x")):
            with self.subTest(rule):
                self.fresh()
                commit(self.repo, "src/a", text=f"first\n{text}\n")
                self.refused(rule, "file src/a, line 2")

    def test_service_formats_are_refused_without_printing_them(self):
        self.destination("me/own")
        header = "Author" + "ization: Bea" + "rer " + "a1B2" * 6
        signing = "signing" + '_key = "' + "c3D4" * 10 + '"'
        for label, text in {**SERVICE_VALUES, "header": header, "signing key": signing}.items():
            with self.subTest(label):
                self.fresh()
                commit(self.repo, "src/a", text=f"first\n{text}\n")
                rule = "assigned-secret" if label in ("header", "signing key") else "token"
                self.refused(rule, "file src/a, line 2", hidden=(text,))

    def test_an_intermediate_commit_counts(self):
        commit(self.repo, "src/a", text=TOKEN + "\n")
        commit(self.repo, "src/a", text="clean\n")
        self.refused("token")

    def test_messages_names_and_refs(self):
        self.message("use " + TOKEN)
        self.refused("token", "commit message, line 1")
        self.fresh()
        commit(self.repo, f"src/{TOKEN}.txt")
        self.refused("token", "<name withheld")
        self.fresh()
        self.refused("token", "new ref number 1", cmd=f"git push origin HEAD:claude/fix-2-{TOKEN}")
        self.refused("token", "new ref number 1", cmd=f"git push origin HEAD:claude/fix-{DASHED}")
        git(self.repo, "tag", "-a", "-m", "to " + TOKEN, "v1", "main")
        git(self.repo, "tag", "-a", "-m", "outer", "v2", "v1")
        self.refused("token", "tag message", cmd="git push origin v2")

    def test_harmless_values_pass(self):
        commit(self.repo, "src/a", text="\n".join([
            "git@github.com:o/r.git uses actions/checkout@v7.0.1",
            'password = "<your-password>"', 'token = os.environ["GH_TOKEN"]', "token: ${{ github.token }}",
            "password: str", "TOKEN_TTL=3600", "postgres://user:${DB_PASSWORD}@host/db", ""]))
        self.passes()

    def test_binary_files(self):
        def make(data):
            self.fresh()
            os.makedirs(os.path.join(self.repo, "src"), exist_ok=True)
            with open(os.path.join(self.repo, "src", "b"), "wb") as f:
                f.write(data)
            git(self.repo, "add", "src/b")
            git(self.repo, "commit", "-q", "-m", "b")

        make(b"\0\1\2 harmless")
        self.refused("binary", "file src/b")
        write(self.repo, ".git/info/attributes", "* -diff\n")
        self.destination("me/own")
        make(b"\0\1\n" + TOKEN.encode() + b"\n")
        self.refused("token")
        make((TOKEN + "\n").encode("utf-16"))
        self.refused("token")
        make(b"\0\1\2 harmless")
        self.passes()

    def test_a_large_first_push(self):
        for n in range(150):
            write(self.repo, f"src/f{n % 10}", "".join(f"line {i} of revision {n}\n" for i in range(400)))
            git(self.repo, "add", "src")
            git(self.repo, "commit", "-q", "-m", f"revision {n}")
        self.clone()
        start = __import__("time").monotonic()
        self.passes()
        self.assertLess(__import__("time").monotonic() - start, 60)


# invented; put together at run time like the values above
VALUE = "hunter2" + "Kd93xq"
NAME = "pass" + "word"


SERVICE_VALUES = {
    "digitalocean": "dop" + "_v1_" + "0f9a" * 16,
    "shopify": "shp" + "at_" + "0f9a" * 8,
    "twilio": "S" + "K" + "0f9a" * 8,
    "telegram": "123456789" + ":A" + "a1B2_-c" * 4 + "d3E4f5",
    "slack webhook": "https://hooks.slack" + ".com/services/T0A1B2C3D/B0A1B2C3D/" + "a1B2" * 6,
    "discord webhook": "https://discord" + ".com/api/webhooks/" + "1234567890" * 2 + "/" + "a1B2_-c3" * 8 + "d4E5",
}


class Pure(unittest.TestCase):
    def rules(self, text):
        found = set()
        for form in (text, content_guard.normalise(text)):
            found |= {rule for rule, _ in content_guard.matches(form)}
        return found

    def found(self, rule, *texts):
        for text in texts:
            with self.subTest(text):
                self.assertIn(rule, self.rules(text))

    def clean(self, *texts):
        for text in texts:
            with self.subTest(text):
                self.assertEqual(self.rules(text), set())

    def test_secrets_in_ordinary_code(self):
        upper = NAME.upper()
        self.found("assigned-secret",
                   f"{NAME}: {VALUE}  # the staging one",
                   f"  api_token: {VALUE} // note",
                   f"MY_TOKEN={VALUE} ./deploy --now",
                   f"docker run -e DB_{upper}={VALUE} image",
                   f"run: env API_TOKEN={VALUE}; make",
                   f"tool --{NAME} {VALUE} --verbose",
                   f"tool --api-token={VALUE}",
                   f"tool --client-secret '{VALUE}'",
                   f'os.environ["API_TOKEN"] = "{VALUE}"',
                   f'{NAME}: str = "{VALUE}"',
                   f'def login({NAME}: Optional[str] = "{VALUE}"):',
                   f'{NAME}: str | None = "{VALUE}"',
                   f"**{NAME.title()}:** {VALUE}",
                   f"- **Admin {NAME}**: `{VALUE}`",
                   f"the {NAME}: `{VALUE}`")
        for mark in ("# ", "#", "## ", "// ", "//", "> ", "> > ", "* ", "1. ", "  # - "):
            self.found("assigned-secret", f"{mark}{NAME}: {VALUE}")
        self.clean(f"# {NAME}: see the vault", "#" * 20000 + " " + NAME)
        self.clean(f"tool --{NAME} $DB_{upper}", "tool --token-file /run/secrets/t0ken-file", f"{NAME}: str",
                   "API_TOKEN=$OTHER_TOKEN make", "token=self.token_v2 # reused", f"**{NAME.title()}:** see the vault",
                   'os.environ["API_TOKEN"] = os.environ["OTHER_TOKEN2"]')

    def test_strong_passwords_are_not_placeholders(self):
        for char in "$*<>{}":
            value = "Hunter2" + char + "kd93Xq"
            with self.subTest(char):
                self.found("assigned-secret", f'{NAME} = "{value}"', f"{NAME} = '{value}'", f"{NAME}: {value}")
                self.found("url-password", "postgres://admin:" + value + "@db.internal/x")
        self.found("assigned-secret", f'{NAME} = "Hunter2...kd93"', f"""{NAME} = "Hunter2'kd93xq" """)
        for slot in ("${DB_PASS_V2}", "$DB_PASS_V2", "<name-2>", "{password2}", "{{ secrets.pw2 }}", "%(pw2)s",
                     "${A1}-${B2}", "$(cat /run/pw2)", "********"):
            with self.subTest(slot):
                self.clean(f'{NAME} = "{slot}"')

    def test_service_tokens_and_webhooks(self):
        for label, text in SERVICE_VALUES.items():
            with self.subTest(label):
                self.assertIn("token", self.rules(text))
        telegram = SERVICE_VALUES["telegram"]
        self.found("token", "https://api.telegram.org/bot" + telegram + "/sendMessage",
                   SERVICE_VALUES["discord webhook"].replace("discord.com/api", "discordapp.com/api/v10"))

    def test_authorization_headers(self):
        header, bearer = "Author" + "ization", "Bea" + "rer " + "a1B2" * 6
        basic = "Bas" + "ic " + base64.b64encode(("admin:" + VALUE).encode()).decode()
        for value in (bearer, basic):
            self.found("assigned-secret", f"{header}: {value}", f"curl -H '{header}: {value}' https://api.internal",
                       f'{{"{header}": "{value}"}}', f'headers["{header}"] = "{value}"',
                       f'req.add_header("{header}", "{value}")', f"'{header}' => '{value}',", f'["{header}"=>"{value}"]')

    def test_signing_keys(self):
        name, value = "signing" + "_key", "a1B2" * 10
        self.found("assigned-secret", f'{name} = "{value}"', f"{name}: {value}", f"{name.upper()}={value} make",
                   f"JWT_{name.upper()}={value}", f"tool --signing-key {value}", f'signingKey = "{value}"',
                   f'{name} = "{"0f9a" * 16}"')
        self.clean(f'{name} = "<your-signing-key>"', f"{name}: ${{{{ secrets.SIGNING_KEY }}}}",
                   f"{name} = settings.signing_key_v2", "\tsigningkey = " + "3AA5C343" + "71567BD2",
                   f"{name.upper()}=" + "0123ABCD" * 5, f'{name} = "~/.ssh/id_ed25519.pub"')

    def test_placeholders_and_documentation_examples_of_service_formats(self):
        header = "Author" + "ization"
        slack = "https://hooks.slack" + ".com/services/"
        aladdin = base64.b64encode(b"Aladdin:open sesame").decode()
        plain = base64.b64encode(("user:" + "password").encode()).decode()
        self.clean(
            "dop" + "_v1_" + "x" * 64, "dop" + "_v1_<your-token>", "shp" + "at_" + "0" * 32, "shp" + "at_" + "X" * 32,
            "S" + "K" + "x" * 32, "S" + "K" + "0" * 32, "SKILL.md and the TASK" + "a1" * 16,
            "123456:" + "ABC-DEF1234ghIkl-zyx57W2v1u123ew11", "123456789:" + "A" * 35,
            "https://api.telegram.org/bot<token>/getMe",
            slack + "T00000000/B00000000/" + "X" * 24, slack + "T.../B.../...",
            "https://discord.com/api/webhooks/{webhook.id}/{webhook.token}",
            f"{header}: Bearer <token>", f"{header}: Bearer $TOKEN", f'"{header}": f"Bearer {{token}}"',
            f"{header}: Bearer ${{{{ github.token }}}}", f"{header}: Bearer YOUR_ACCESS_TOKEN",
            f"{header}: Bearer " + "mF_9.B5f-4." + "1JqM", f"{header}: Bearer your-token-goes-here-123",
            f"{header}: Basic <base64 credentials>", f"{header}: Basic " + aladdin, f"{header}: Basic " + plain,
            f"{header}: Basic authentication is required", f"'{header}' => 'Bearer ' . $token,",
            f'"{header}" => "Bearer #{{token}}"')

    def test_fixed_start_keys_and_tokens(self):
        pem = base64.b64encode(("-----BEGIN " + "RSA PRIVATE KEY-----\nMIIabc\n").encode()).decode()
        cert = base64.b64encode(("-----BEGIN " + "CERTIFICATE-----\nMIIabc\n-----END\n").encode()).decode()
        self.found("private-key", "    client-key-data: " + pem, "AGE-SECRET-" + "KEY-1" + "Q7" * 29)
        self.clean("    client-certificate-data: " + cert)
        self.found("token", "tskey-" + "auth-kAbc123CNTRL-" + "a1B2" * 6, "xapp-" + "1-A0123-456-" + "ab12" * 8)


def every(text, form):
    return "".join(form(c) for c in text)


def bytes_of(text, codec, form):
    return "".join(form % b for b in text.encode(codec))


def between(text, extra):
    """`extra` after every second character, so no word or number survives as written."""
    return "".join(c + (extra if i % 2 else "") for i, c in enumerate(text))


def fullwidth(text):
    return every(text, lambda c: chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else "\u3000" if c == " " else c)


ENCODINGS = {
    "as written": lambda t: t,
    "\\u": lambda t: every(t, lambda c: "\\u%04x" % ord(c)),
    "\\U": lambda t: every(t, lambda c: "\\U%08x" % ord(c)),
    "\\x utf-8": lambda t: bytes_of(t, "utf-8", "\\x%02x"),
    "\\x latin-1": lambda t: bytes_of(t, "latin-1", "\\x%02x"),
    "octal": lambda t: bytes_of(t, "utf-8", "\\%03o"),
    "json": json.dumps,
    "json of json": lambda t: json.dumps(json.dumps(t)),
    "markdown": lambda t: re.sub(r"([^\w\s])", r"\\\1", t),
    "percent utf-8": lambda t: bytes_of(t, "utf-8", "%%%02X"),
    "percent latin-1": lambda t: bytes_of(t, "latin-1", "%%%02x"),
    "percent twice": lambda t: bytes_of(t, "utf-8", "%%%02X").replace("%", "%25"),
    "decimal entities": lambda t: every(t, lambda c: "&#%d;" % ord(c)),
    "hex entities": lambda t: every(t, lambda c: "&#x%x;" % ord(c)),
    "nested entities": lambda t: every(t, lambda c: "&amp;amp;#%d;" % ord(c)),
    "percent in entities": lambda t: bytes_of(t, "utf-8", "%%%02X").replace("%", "&#37;"),
    "fullwidth": fullwidth,
    "fullwidth percent": lambda t: fullwidth(bytes_of(t, "utf-8", "%%%02X")),
    "zero-width space": lambda t: between(t, "\u200b"),
    "zero-width joiner": lambda t: between(t, "\u200d"),
    "soft hyphen": lambda t: between(t, "\u00ad"),
    "byte order mark": lambda t: between(t, "\ufeff"),
    "variation selector": lambda t: between(t, "\ufe0f"),
    "invisible as entity": lambda t: between(t, "&shy;"),
    "nuls": lambda t: between(t, "\0"),
}
# bytes of a file
BYTES = {
    "latin-1": lambda t: t.encode("latin-1"),
    "windows-1252": lambda t: t.encode("cp1252"),
    "utf-8 with a mark": lambda t: t.encode("utf-8-sig"),
    "utf-16": lambda t: t.encode("utf-16"),
    "utf-16 big endian": lambda t: t.encode("utf-16-be"),
}
DASH_FORMS = ["\u2010", "\u2011", "\u2012", "\u2013", "\u2014", "\u2015", "\u2212", "\u2043", "\u2e3a", "\ufe58",
              "\ufe63", "\uff0d", "&ndash;", "&mdash;", "&minus;", "%E2%80%93", "\\u2011"]
SPACE_FORMS = ["\t", "\u00a0", "\u1680", "\u2000", "\u2002", "\u2003", "\u2007", "\u2009", "\u200a", "\u202f",
               "\u205f", "\u3000", "\u2028", "\u2800", "&nbsp;", "&thinsp;", "%20", "%C2%A0", "\\u00a0", "\\t"]

TITLE = "Gr\u00f8d-bordet p\u00e5 l\u00f8rdage f\u00e5r vinger"
SAMPLES = [
    ("token", TOKEN),
    ("token", DASHED),
    ("private-key", PEM),
    ("assigned-secret", "pass" + 'word = "hunter2-' + 'Kd93"'),
    ("url-password", "postgres://admin:" + "s3cretpw" + "@db.internal/x"),
    ("private-title", "see " + TITLE),
]


class Variants(unittest.TestCase):
    """Every rule through every encoding and separator, on both sides of a title comparison."""

    def found(self, text, title=TITLE):
        terms = content_guard.Terms()
        terms.add(content_guard.words(content_guard.normalise(title)))
        scan = content_guard.Scan(None, True, terms)
        scan.text([(7, text)], "0" * 40, "file", "src/a")
        return {(f[0], f[5]) for f in scan.findings}

    def check(self, rule, text, **kw):
        self.assertIn((rule, 7), self.found(text, **kw), ascii(text))

    def test_encodings(self):
        for label, encode in ENCODINGS.items():
            for rule, sample in SAMPLES:
                with self.subTest(label, rule=rule, sample=sample[:8]):
                    self.check(rule, encode(sample))

    def test_bytes_that_are_not_utf_8(self):
        for label, encode in BYTES.items():
            for rule, sample in SAMPLES:
                with self.subTest(label, rule=rule, sample=sample[:8]):
                    self.check(rule, content_guard.as_text(encode(sample)))

    def test_dashes_and_spaces(self):
        for plain, forms in (("-", DASH_FORMS), (" ", SPACE_FORMS)):
            for form in forms:
                for rule, sample in SAMPLES:
                    # a quoted value with a space in it is a sentence, not a password
                    if plain in sample:
                        with self.subTest(form=ascii(form), rule=rule, sample=sample[:8]):
                            self.check(rule, sample.replace(plain, form))

    def test_encoded_titles(self):
        for label, encode in ENCODINGS.items():
            with self.subTest(label):
                self.check("private-title", TITLE, title=encode(TITLE))

    def names(self, name):
        scan = content_guard.Scan(None, True, None)
        scan.name(name, "0" * 40, "file name", name)
        return {f[0] for f in scan.findings}

    def test_names(self):
        for label, name in (("percent", bytes_of("src/" + TOKEN, "utf-8", "%%%02X")),
                            ("surrogate", "\udcf8-" + TOKEN)):
            with self.subTest(label):
                self.assertIn("token", self.names(name))

    def test_names_are_normalised(self):
        for dash in ("\u2013", "%2D", "&#45;"):
            with self.subTest(dash=dash):
                self.assertIn("token", self.names("claude/fix-2-" + DASHED.replace("-", dash)))

    def test_line_numbers_stay(self):
        scan = content_guard.Scan(None, True, None)
        scan.text([(3, "a\\nb\\n\\nc\u2028d"), (4, "x\\n" + "pass" + "word: " + VALUE), (9, "use " + TOKEN)],
                  "0" * 40, "file", "src/a")
        self.assertEqual({(f[0], f[5]) for f in scan.findings}, {("assigned-secret", 4), ("token", 9)})

    def test_what_only_the_text_as_written_shows(self):
        for rule, text in (("assigned-secret", "pass" + 'word = "Hunter2' + '\\tkd93Xq"'),
                           ("url-password", "postgres://admin:" + "ab%40" + "cd9" + "@db.internal/x")):
            with self.subTest(rule):
                self.assertNotIn(rule, {r for r, _ in content_guard.matches(content_guard.normalise(text))})
                self.check(rule, text)


class Encodings(Content):
    def title(self, title):
        self.state["acme/hidden"]["titles"] = [title]
        self.save()
        self.clone()

    def raw(self, data):
        self.fresh()
        os.makedirs(os.path.join(self.repo, "src"), exist_ok=True)
        with open(os.path.join(self.repo, "src", "a"), "wb") as f:
            f.write(data)
        git(self.repo, "add", "src/a")
        git(self.repo, "commit", "-q", "-m", "a")

    def test_titles_after_ordinary_conversion(self):
        title = "R\u00f8dgr\u00f8d & fl\u00f8de p\u00e5 l\u00f8rdagsbordet"
        self.title(title)
        for label, data in (
            ("json", json.dumps([{"title": title}]).encode()),
            ("json after a newline escape", json.dumps("list:\n" + title).encode()),
            ("latin-1", f"- {title}\n".encode("latin-1")),
            ("html", title.replace("&", "&amp;").encode()),
            ("escaped twice", title.replace("&", "&amp;amp;").encode()),
            ("entities", title.replace("\u00f8", "&oslash;").replace("\u00e5", "&#229;").encode()),
            ("percent", __import__("urllib.parse").parse.quote(title).encode()),
        ):
            with self.subTest(label):
                self.raw(data)
                self.refused("private-title", hidden=(title, "dagsbordet"))

    def test_a_latin_1_commit_message(self):
        title = "Bl\u00e5b\u00e6r \u00f8delagde hele syltet\u00f8jet"
        self.title(title)
        git(self.repo, "commit", "-q", "--allow-empty", "-m", "x")
        path = os.path.join(self.tmp.name, "msg")
        with open(path, "wb") as f:
            f.write(title.encode("latin-1"))
        tree = git(self.repo, "rev-parse", "HEAD^{tree}").strip()
        raw = (f"tree {tree}\nparent {git(self.repo, 'rev-parse', 'HEAD').strip()}\n"
               "author a <a@example.com> 1 +0000\ncommitter a <a@example.com> 1 +0000\n\n").encode()
        self.write_object("commit", raw + title.encode("latin-1") + b"\n")
        self.refused("private-title", "commit message", hidden=(title,))

    def write_object(self, kind, data):
        sha = subprocess.run(["git", "-C", self.repo, "hash-object", "-t", kind, "-w", "--stdin", "--literally"],
                             input=data, capture_output=True, check=True, env=self.env()).stdout.decode().strip()
        git(self.repo, "reset", "-q", "--soft", sha)

    def test_extra_headers_of_a_commit_are_read(self):
        tree = git(self.repo, "rev-parse", "HEAD^{tree}").strip()
        parent = git(self.repo, "rev-parse", "HEAD").strip()
        self.write_object("commit", (f"tree {tree}\nparent {parent}\nauthor a <a@example.com> 1 +0000\n"
                                     f"committer a <a@example.com> 1 +0000\nx-note {TOKEN}\n\nx\n").encode())
        self.refused("token", "commit header")


class RootNames(Content):
    def test_a_root_entry_named_after_a_private_title_is_not_printed(self):
        self.clone()
        for path in (TITLES[0] + ".md", TITLES[1] + "/notes.md"):
            with self.subTest(path):
                self.fresh()
                commit(self.repo, path)
                out = self.refused("private-title", "<name withheld", "repo root", "name withheld")
                self.assertNotIn("zebra", out.lower())
                self.assertNotIn("toaster", out.lower())

    def test_also_when_the_content_check_cannot_run(self):
        self.clone(repo="acme/gone")
        commit(self.repo, TITLES[0] + ".md")
        self.refused("could not be looked up", "name withheld")

    def test_an_ordinary_name_is_still_named(self):
        commit(self.repo, "stray.txt")
        self.refused("'stray.txt'", "repo root")


# only gitleaks knows this one: the guard's own rules leave Stripe test keys alone
TEST_KEY = "sk_" + "test_" + "4eC39HqLyjWZ" + "pT81mXv5Qs2d"


class Gitleaks(Content):
    def answer(self, **kw):
        write(self.tmp.name, "bin/gitleaks.json", json.dumps(kw))

    def calls(self):
        log = os.path.join(self.tmp.name, "bin", "gitleaks.log")
        if not os.path.exists(log):
            return []
        with open(log) as f:
            calls = [json.loads(line) for line in f]
        os.remove(log)
        return calls

    def head(self, ref="HEAD"):
        return git(self.repo, "rev-parse", ref).strip()

    def revs(self, *args):
        return sorted(git(self.repo, "rev-list", *args).split())

    def scanned(self):
        return sorted(c for call in self.calls() for c in call["commits"])

    def leak(self, path="src/a", line=1, rule="stripe-access-token", commit_id=None):
        return {"RuleID": rule, "Commit": commit_id or self.head(), "File": path, "StartLine": line,
                "EndLine": line, "Match": TOKEN, "Secret": TOKEN}

    def publish(self, path, text):
        """Commit `path` on the default branch of the target."""
        git(self.repo, "switch", "-q", "main")
        commit(self.repo, path, text=text)
        subprocess.run(["git", "-C", self.repo, "push", "-q", "--no-verify", "origin", "main"], check=True,
                       env=self.env())
        git(self.repo, "switch", "-q", BRANCH)

    def test_it_reads_exactly_the_commits_being_pushed(self):
        commit(self.repo, "src/a", text="one\n")
        commit(self.repo, "src/a", text="two\n")
        expected = self.revs("main..HEAD")
        self.passes()  # a new branch
        self.assertEqual(self.scanned(), expected)
        old = self.head()
        commit(self.repo, "src/a", text="three\n")
        self.passes()  # an update
        self.assertEqual(self.scanned(), self.revs(f"{old}..HEAD"))
        for n in (1, 2):  # several refs at once
            git(self.repo, "switch", "-q", "-c", f"claude/fix-{n}-more", "main")
            commit(self.repo, f"src/more{n}")
        expected = self.revs("claude/fix-1-more", "claude/fix-2-more", "^main")
        self.passes("git push origin claude/fix-1-more claude/fix-2-more")
        self.assertEqual(self.scanned(), expected)

    def test_a_finding_is_named_but_not_shown(self):
        commit(self.repo, "src/a", text="x\ny\n")
        self.answer(report=[self.leak(line=2)])
        self.refused(f"gitleaks:stripe-access-token: commit {self.head()[:12]}, file src/a, line 2")

    def test_a_finding_in_a_file_with_a_withheld_name(self):
        commit(self.repo, f"src/{TOKEN}")
        self.answer(report=[self.leak(path=f"src/{TOKEN}")])
        self.refused("gitleaks:stripe-access-token", "name withheld")

    def test_a_merge_counts_only_what_no_parent_had(self):
        self.publish("src/theirs", "from main\n")
        commit(self.repo, "src/a", text="mine\n")
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "main")
        write(self.repo, "src/a", "mine\nresolved\n")
        git(self.repo, "add", "src/a")
        git(self.repo, "commit", "-q", "-m", "merge")
        merge = self.head()
        self.answer(report=[self.leak(path="src/theirs", commit_id=merge), self.leak(line=1, commit_id=merge)])
        self.passes()
        self.assertIn(merge, self.scanned())
        self.passes(f"git push origin :{BRANCH}")
        self.answer(report=[self.leak(line=2, commit_id=merge)])
        self.refused("file src/a, line 2")

    def test_the_config_and_ignores_come_from_the_default_branch(self):
        for name in (".gitleaks.toml", ".gitleaksignore"):
            write(self.repo, name, "pushed\n")
        git(self.repo, "add", ".gitleaks.toml", ".gitleaksignore")
        git(self.repo, "commit", "-q", "-m", "switch it off")
        self.passes()
        [call] = self.calls()
        self.assertEqual(call["config"], "[extend]\nuseDefault = true\n")
        self.assertEqual(call["ignore"], "")
        self.assertEqual(call["folder"], [".git", ".gitleaks.toml", ".gitleaksignore"])
        for flag in ("--ignore-gitleaks-allow", "--redact"):
            self.assertIn(flag, call["args"])
        self.publish(".gitleaksignore", "checked:by:hand:1\n")
        self.publish(".gitleaks.toml", "# merged\n")
        commit(self.repo, "src/b")
        self.passes()
        [call] = self.calls()
        self.assertEqual((call["config"], call["ignore"]), ("# merged\n", "checked:by:hand:1\n"))

    def test_a_gitleaks_that_fails_refuses_the_push(self):
        commit(self.repo, "src/a", text="x\n")
        odd = dict(self.leak(), StartLine="1")
        for label, answer in (("crash", {"exit": 2, "stderr": "panic: " + TOKEN}),
                              ("usage or fatal", {"exit": 1}),
                              ("git failed inside it", {"stderr": "8:26PM ERR [git] fatal: " + TOKEN + "\n"}),
                              ("no report", {"stdout": ""}),
                              ("not a report", {"stdout": "{\"a\": 1}"}),
                              ("leaks but none listed", {"exit": 3}),
                              ("listed but no leaks", {"report": [self.leak()], "exit": 0}),
                              ("odd entry", {"stdout": json.dumps([odd]), "exit": 3})):
            with self.subTest(label):
                self.answer(**answer)
                self.refused("content check could not run", "gitleaks")
        self.stub("bin/gitleaks", "#!/nowhere/at/all\n")
        self.refused("did not run to the end")

    def test_missing_gitleaks_warns_loudly_and_the_own_rules_still_judge(self):
        with open(os.path.join(self.repo, ".git", "hooks", "content_guard.py"), "a") as f:
            f.write("\nfind_gitleaks = lambda: None\n")
        commit(self.repo, "src/a", text="x\n")
        r = self.sh(self.PUSH)
        self.assertEqual(r.returncode, 0, r.stderr)
        warning = [line for line in r.stderr.splitlines() if line.startswith("!!!")]
        self.assertGreaterEqual(len(warning), 3)
        self.assertIn("gitleaks is NOT installed", r.stderr)
        self.assertIn("ONLY with the guard's own built-in patterns", r.stderr)
        commit(self.repo, "src/a", text=TOKEN + "\n")
        self.assertIn("gitleaks is NOT installed", self.refused("token: commit"))

    def read_like_gitleaks(self, commits):
        """What `git log` printed for gitleaks(), and what it was started with."""
        self.stub("bin/reader", LOG_READER)
        content_guard.gitleaks(os.path.join(self.tmp.name, "bin", "reader"), os.path.join(self.repo, ".git"),
                               commits, None, None)
        with open(os.path.join(self.tmp.name, "bin", "read.json")) as f:
            return json.load(f)

    def test_no_setting_of_the_user_changes_what_it_reads(self):
        git(self.repo, "switch", "-q", "--orphan", "claude/fix-9-orphan")
        write(self.repo, ".git/info/attributes", "src/b -diff\nsrc/c diff=upper\n")
        for name in ("src/a", "src/b", "src/c"):
            write(self.repo, name, f"text of {name}\n")
        git(self.repo, "add", "src")
        git(self.repo, "commit", "-q", "-m", "root")
        sha = self.head()
        for key, value in (("diff.upper.textconv", "sed s/text/TEXT/"), ("diff.external", "true"),
                           ("color.ui", "always")):
            git(self.repo, "config", key, value)
        git(self.repo, "notes", "add", "-m", "a note")
        commit(self.repo, "src/a", text="other\n")
        git(self.repo, "replace", sha, self.head())
        for key, value in LOG_SETTINGS:
            with self.subTest(f"{key}={value}"):
                git(self.repo, "config", key, value)
                read = self.read_like_gitleaks([sha])
                git(self.repo, "config", "--unset", key)
                self.assertEqual(read["exit"], 0)
                self.assertTrue(read["log"].startswith(f"commit {sha}\nAuthor: "), read["log"][:80])
                self.assertRegex(read["log"], r"\nDate:   \w{3} \w{3} \d+ ")
                for name in ("src/a", "src/b", "src/c"):
                    self.assertIn(f"diff --git a/{name} b/{name}\n", read["log"])
                    self.assertIn(f"\n+text of {name}\n", read["log"])
                self.assertNotIn("a note", read["log"])
        # git log runs no external diff unless asked to, so nothing above can tell
        self.assertIn("--no-ext-diff", read["options"])

    def test_variables_of_gitleaks_and_of_git_hooks_are_not_handed_on(self):
        head = self.head()
        with mock.patch.dict(os.environ, {"GITLEAKS_CONFIG": "x", "GITLEAKS_ENABLE": "x", "GIT_DIR": "/nowhere",
                                          "GIT_CONFIG_PARAMETERS": "'format.pretty=oneline'"}):
            read = self.read_like_gitleaks([head])
        self.assertEqual(read["exit"], 0)
        for name in ("GITLEAKS_CONFIG", "GITLEAKS_ENABLE", "GIT_DIR", "GIT_CONFIG_PARAMETERS"):
            self.assertNotIn(name, read["env"])
        self.assertIn("GIT_NO_REPLACE_OBJECTS", read["env"])

    def test_many_commits_are_read_in_batches(self):
        for n in range(5):
            commit(self.repo, "src/a", text=f"{n}\n")
        commits = git(self.repo, "rev-list", "main..HEAD").split()
        self.answer(report=[self.leak(commit_id=commits[0]), self.leak(commit_id=commits[-1])])
        with mock.patch.object(content_guard, "GITLEAKS_BATCH", 2):
            found = content_guard.gitleaks(os.path.join(self.tmp.name, "bin", "gitleaks"),
                                           os.path.join(self.repo, ".git"), commits, None, None)
        self.assertEqual([call["commits"] for call in self.calls()], [commits[:2], commits[2:4], commits[4:]])
        self.assertEqual([x[1] for x in found], [commits[0], commits[-1]])
        self.assertEqual(content_guard.GITLEAKS_BATCH, 500)

    def test_the_own_rules_read_what_gitleaks_skips(self):
        self.destination("me/own")
        for name in ("package-lock.json", "go.sum", "logo.svg", "scan.pdf", "node_modules/x.js"):
            with self.subTest(name):
                self.fresh()
                commit(self.repo, f"src/{name}", text=f"{TOKEN}\n")
                self.refused("token: commit", f"file src/{name}, line 1", hidden=(TOKEN,))

    def test_where_it_is_looked_for(self):
        home, other = os.path.join(self.tmp.name, "home"), os.path.join(self.tmp.name, "bin")
        self.stub("home/.local/bin/gitleaks", GITLEAKS)
        empty = os.path.join(self.tmp.name, "xdg")
        dirs = ("~/.local/bin", os.path.join(self.tmp.name, "none"))
        with mock.patch.object(content_guard, "GITLEAKS_DIRS", dirs):
            with mock.patch.dict(os.environ, {"PATH": other, "HOME": home}):
                self.assertEqual(content_guard.find_gitleaks(), os.path.join(other, "gitleaks"))
            with mock.patch.dict(os.environ, {"PATH": os.path.relpath(other) + os.pathsep + empty, "HOME": home}):
                self.assertEqual(content_guard.find_gitleaks(), os.path.join(home, ".local/bin/gitleaks"))
            with mock.patch.dict(os.environ, {"PATH": empty, "HOME": empty}):
                self.assertIsNone(content_guard.find_gitleaks())

    def test_a_gitleaks_that_hangs_refuses(self):
        self.stub("bin/slow", "#!/bin/sh\nexec sleep 30\n")
        with mock.patch.object(content_guard, "GITLEAKS_TIMEOUT", 0.2):
            with self.assertRaisesRegex(content_guard.Error, "TimeoutExpired"):
                content_guard.gitleaks(os.path.join(self.tmp.name, "bin", "slow"), self.repo, ["a" * 40], None, None)


REAL = content_guard.find_gitleaks()


@unittest.skipUnless(REAL, "gitleaks is not installed")
class RealGitleaks(Content):
    publish = Gitleaks.publish

    def setUp(self):
        super().setUp()
        os.remove(os.path.join(self.tmp.name, "bin", "gitleaks"))
        os.symlink(REAL, os.path.join(self.tmp.name, "bin", "gitleaks"))

    def test_no_setting_of_the_user_hides_a_finding(self):
        commit(self.repo, "src/a", text=f"one\nkey = {TEST_KEY}\n")
        sha = git(self.repo, "rev-parse", "HEAD").strip()
        git(self.repo, "notes", "add", "-m", "a note")
        for key, value in LOG_SETTINGS:
            with self.subTest(f"{key}={value}"):
                git(self.repo, "config", key, value)
                self.refused(f"gitleaks:stripe-access-token: commit {sha[:12]}, file src/a, line 2",
                             hidden=(TEST_KEY,))
                git(self.repo, "config", "--unset", key)

    def test_what_is_pushed_cannot_switch_it_off(self):
        git(self.repo, "config", "diff.noprefix", "true")
        for name, text in ((".gitattributes", "* -diff\n"), (".gitleaks.toml", "[allowlist]\npaths = ['.*']\n"),
                           ("src/a", f"one\ntwo\nkey = {TEST_KEY} # gitleaks:allow\n")):
            write(self.repo, name, text)
        git(self.repo, "add", ".gitattributes", ".gitleaks.toml", "src/a")
        git(self.repo, "commit", "-q", "-m", "key")
        sha = git(self.repo, "rev-parse", "HEAD").strip()
        fingerprint = f"{sha}:src/a:stripe-access-token:3\n"
        write(self.repo, ".gitleaksignore", fingerprint)  # in the working tree only
        out = self.refused(f"gitleaks:stripe-access-token: commit {sha[:12]}, file src/a, line 3",
                           hidden=(TEST_KEY,))
        self.assertNotIn("WARNING", out)
        os.remove(os.path.join(self.repo, ".gitleaksignore"))
        self.publish(".gitleaksignore", fingerprint)
        self.passes()

    def test_merging_the_default_branch_in_is_no_finding(self):
        commit(self.repo, "src/a", text="mine\n")
        self.publish("src/theirs", f"key = {TEST_KEY}\n")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "merge", "main")
        self.passes()
        write(self.repo, "src/b", "clean\n")
        git(self.repo, "switch", "-q", "-c", "side", "main")
        commit(self.repo, "src/side")
        git(self.repo, "switch", "-q", BRANCH)
        git(self.repo, "merge", "-q", "--no-ff", "--no-commit", "side")
        commit(self.repo, "src/b", text=f"a\nkey = {TEST_KEY}\n")  # added by the merge itself
        self.refused("gitleaks:stripe-access-token", "file src/b, line 2", hidden=(TEST_KEY,))


class History(Content):
    def test_the_first_commit_of_a_repo_is_read(self):
        git(self.repo, "switch", "-q", "--orphan", "claude/fix-9-orphan")
        commit(self.repo, "src/a", text=TOKEN + "\n")
        self.assertEqual(git(self.repo, "rev-list", "--count", "HEAD").strip(), "1")
        self.refused("token", "file src/a", cmd="git push origin HEAD")

    def test_set_url_to_a_new_public_repo_judges_the_history_again(self):
        self.destination("me/own")
        commit(self.repo, "src/a", text=BINARY)
        self.passes()  # to the private repo; the tracking ref now holds the commit
        empty = os.path.join(self.tmp.name, "served", "pub", "new")
        subprocess.run(["git", "init", "-q", "--bare", empty], check=True)
        self.state["pub/new"] = {"private": False, "titles": []}
        self.save()
        self.destination("pub/new")
        commit(self.repo, "src/b")
        r = self.sh(self.PUSH)
        self.assertIn("Blocked by botvaerk-guard", r.stderr, r.stderr)
        self.assertIn("binary: commit", r.stderr)
        self.assertEqual(subprocess.run(["git", "-C", empty, "for-each-ref"], capture_output=True).stdout, b"")

    def test_a_fetched_title_is_normalised(self):
        self.clone()
        self.state["acme/hidden"]["titles"] = [TITLES[0].replace("a", "&#97;").replace("o", "o\u200b")]
        self.save()
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.refused("private-title", "file src/a")

    def move_on(self, where, branch="main"):
        """A commit on `branch` of the bare repo `where` that this clone has not fetched."""
        other = os.path.join(self.tmp.name, "other" + os.urandom(3).hex())
        subprocess.run(["git", "clone", "-q", where, other], check=True, env=self.env())
        git(other, "switch", "-q", "-C", branch)
        commit(other, "src/elsewhere", text=os.urandom(6).hex() + "\n")
        subprocess.run(["git", "-C", other, "push", "-q", "origin", branch], check=True, env=self.env())

    def old_finding_on_main(self):
        git(self.repo, "switch", "-q", "main")
        commit(self.repo, "src/old", text=TOKEN + "\n")
        subprocess.run(["git", "-C", self.repo, "push", "-q", "--no-verify", "origin", "main"], check=True,
                       env=self.env())
        git(self.repo, "switch", "-q", "-C", BRANCH, "main")
        commit(self.repo, "src/a", text="nothing to see\n")

    def test_a_new_branch_after_main_moved_is_told_to_fetch_and_nothing_else(self):
        self.old_finding_on_main()
        self.move_on(self.remote)
        out = self.refused("run git fetch and push again")
        for text in ("content check", "token:", "src/old", "rewrite", "Remove it"):
            self.assertNotIn(text, out)
        subprocess.run(["git", "-C", self.repo, "fetch", "-q", "origin"], check=True, env=self.env())
        self.passes()

    def test_refs_a_fetch_would_not_bring_do_not_block(self):
        self.old_finding_on_main()
        self.move_on(self.remote, "someone-elses")
        self.passes()

    def test_set_url_to_a_public_repo_with_its_own_commit(self):
        self.destination("me/own")
        commit(self.repo, "src/a", text=BINARY)
        self.passes()
        new = os.path.join(self.tmp.name, "served", "pub", "new")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", new], check=True)
        self.move_on(new)
        self.state["pub/new"] = {"private": False, "titles": []}
        self.save()
        self.destination("pub/new")
        commit(self.repo, "src/b")
        for expected in ("run git fetch and push again", "binary: commit"):
            r = self.sh(self.PUSH)
            self.assertIn(expected, r.stderr, r.stderr)
            self.assertNotIn(BRANCH, subprocess.run(["git", "-C", new, "for-each-ref"], capture_output=True,
                                                    text=True).stdout)
            subprocess.run(["git", "-C", self.repo, "fetch", "-q", "origin"], check=True, env=self.env())

    def test_a_title_that_runs_from_an_old_line_into_a_new_one(self):
        self.clone()
        commit(self.repo, "src/a", text="zebra invoices vanish\n")
        subprocess.run(["git", "-C", self.repo, "push", "-q", "--no-verify", "origin", BRANCH], check=True,
                       env=self.env())
        commit(self.repo, "src/a", text="zebra invoices vanish\nafter the lunar export\n")
        self.refused("private-title", "line 2")


class Edges(Content):
    def test_a_file_over_the_limit_is_a_finding(self):
        commit(self.repo, "src/a", text="x\n" * (content_guard.MAX_BLOB // 2 + 1))
        self.refused("too-large")

    def test_an_internal_repo_is_public(self):
        self.stub("bin/gh", GH.replace('"private" if repo["private"] else "public"', '"internal"'))
        self.destination("me/own")
        commit(self.repo, "src/a", text=BINARY)
        self.refused("binary")

    def test_a_git_lfs_pointer_is_refused(self):
        commit(self.repo, "src/a", text="version https://git-lfs.github.com/spec/v1\noid sha256:ab\nsize 1\n")
        self.refused("binary")

    def test_the_session_folder_is_searched_for_private_clones(self):
        session = os.path.join(self.tmp.name, "session")
        os.makedirs(session)
        self.clone(name=os.path.join("session", "hidden"))
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.refused("private-title", cmd=f"CLAUDE_PROJECT_DIR={session} {self.PUSH}")


class Unexpected(unittest.TestCase):
    def test_the_text_of_an_unexpected_error_is_not_printed(self):
        import prepush
        repo = mock.Mock()
        repo.git.return_value = (0, "")
        repo.read_published.return_value = None
        with mock.patch.object(content_guard, "check", side_effect=ValueError("read: " + TOKEN)):
            with self.assertRaises(prepush.Refuse) as caught:
                prepush.check_content(repo, None, "url", [], [], [])
        self.assertIn("ValueError", str(caught.exception))
        self.assertNotIn(TOKEN, str(caught.exception))


class AllowFile(Content):
    def allow(self, *entries, push=True):
        text = json.dumps({"allow": list(entries)})
        git(self.repo, "switch", "-q", "main")
        commit(self.repo, content_guard.ALLOWFILE, text=text)
        if push:
            subprocess.run(["git", "-C", self.repo, "push", "-q", "--no-verify", "origin", "main"], check=True,
                           env=self.env())
        git(self.repo, "switch", "-q", BRANCH)

    def blob(self, path):
        return git(self.repo, "rev-parse", f"HEAD:{path}").strip()

    def test_a_merged_entry_allows_exactly_that_file_version(self):
        commit(self.repo, "src/a", text=TOKEN + "\n")
        self.allow({"rule": "token", "path": "src/a", "blob": self.blob("src/a"), "reason": "made up"})
        self.passes()
        commit(self.repo, "src/a", text=TOKEN + "\nmore\n" + TOKEN[::-1] + " " + DASHED + "\n")
        self.refused("token", "line 3", hidden=(DASHED,))

    def test_a_merged_entry_for_a_commit_message(self):
        self.message("use " + TOKEN)
        self.allow({"rule": "token", "commit": git(self.repo, "rev-parse", "HEAD").strip()})
        self.passes()

    def test_an_entry_that_is_not_merged_does_nothing(self):
        commit(self.repo, "src/a", text=TOKEN + "\n")
        entry = {"rule": "token", "path": "src/a", "blob": self.blob("src/a")}
        write(self.repo, content_guard.ALLOWFILE, json.dumps({"allow": [entry]}))
        self.refused("token")
        git(self.repo, "add", content_guard.ALLOWFILE)
        git(self.repo, "commit", "-q", "-m", "allow myself")
        self.refused("token")

    def test_private_titles_cannot_be_allowed_and_wildcards_do_not_exist(self):
        commit(self.repo, "src/a", text="x1\n")
        for entry in ({"rule": "private-title", "path": "src/a", "blob": self.blob("src/a")},
                      {"rule": "private-term", "commit": "a" * 40}, {"rule": "token", "path": "src/a"},
                      {"rule": "token", "path": "src/a", "blob": "*"}, {"rule": "*", "commit": "a" * 40},
                      {"rule": "cpr", "path": "src/a"}, {"rule": "email", "commit": "*"}):
            with self.subTest(entry):
                git(self.repo, "switch", "-q", "main")
                write(self.repo, content_guard.ALLOWFILE, json.dumps({"allow": [entry]}))
                git(self.repo, "add", content_guard.ALLOWFILE)
                git(self.repo, "commit", "-q", "-m", "allow")
                git(self.repo, "update-ref", "refs/remotes/origin/main", "HEAD")
                git(self.repo, "switch", "-q", BRANCH)
                self.refused("is not valid")


class Retired(Content):
    """Personal data is no longer looked for; settings written for that check do no harm (#497)."""

    allow = AllowFile.allow

    def test_personal_data_passes_on_public_and_private_destinations(self):
        data = f"born {CPR}\nwrite {EMAIL}\ncall {PHONE}\ntlf. {PHONE[4:]}\n"
        name = f"{CPR}-{EMAIL}-{PHONE.replace(' ', '')}"
        for number, repo in enumerate(("pub/app", "me/own")):
            with self.subTest(repo):
                self.destination(repo)
                self.fresh()
                commit(self.repo, f"src/{name}", text=data)
                self.message(data, path=f"src/note{number}")
                git(self.repo, "tag", "-a", "-m", data, f"v{number}", "HEAD")
                self.passes(f"git push origin HEAD:claude/fix-{number}-{name} v{number}")

    def test_old_allow_entries_and_extra_terms_do_not_stop_a_push(self):
        self.sources({"extra_terms": ["nothing to see"]})
        self.allow({"rule": "cpr", "path": "src/a", "blob": "a" * 40}, {"rule": "email", "commit": "b" * 40},
                   {"rule": "phone", "commit": "c" * 40, "reason": "old"})
        commit(self.repo, "src/a", text="nothing to see\n")
        self.passes()
        commit(self.repo, "src/a", text=TOKEN + "\n")
        self.refused("token")


class RetiredSettings(unittest.TestCase):
    def test_extra_terms_are_read_and_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            write(folder, "private.json", json.dumps({"private_repos": ["Acme/Hidden"], "extra_terms": [""]}))
            with mock.patch.dict(os.environ, {content_guard.SOURCES_ENV: os.path.join(folder, "private.json")}):
                self.assertEqual(content_guard.sources_file(None), ["acme/hidden"])

    def test_allow_entries_of_gone_rules_are_valid(self):
        entries = [{"rule": rule, "commit": "a" * 40} for rule in ("cpr", "email", "phone")]
        self.assertEqual(len(content_guard.allowances(json.dumps({"allow": entries}))), 3)


class FailClosed(Content):
    def setUp(self):
        super().setUp()
        commit(self.repo, "src/a", text="nothing to see\n")

    def test_clean_push_passes_and_asks_github_com(self):
        self.clone()
        self.passes()
        with open(os.path.join(self.tmp.name, "gh.json.log")) as f:
            self.assertTrue(all("--hostname github.com" in line for line in f))

    def test_title_lookups(self):
        self.clone()
        for answer in ('{"message": "rate limited"}', "not json", '[{"number": 1}]'):
            with self.subTest(answer):
                self.state["acme/hidden"]["answer"] = answer
                self.save()
                self.refused("could not be fetched")
        # never an empty page: cut off
        self.state["acme/hidden"]["answer"] = '[{"title": "a"}]'
        self.save()
        self.refused("cut short")

    def test_visibility_lookup_of_a_nearby_clone(self):
        self.clone(repo="acme/gone")
        self.refused("visibility", "could not be looked up")

    def test_a_configured_repo_that_cannot_be_read(self):
        self.sources({"private_repos": ["acme/gone"]})
        self.refused("could not be fetched")

    def test_unreadable_sources_file(self):
        for data in ("{", '{"private_repo": []}', '{"private_repos": ["not a repo"]}'):
            with self.subTest(data):
                self.sources(data)
                self.refused("private sources file")

    def test_sources_env_override(self):
        write(self.tmp.name, "mine.json", json.dumps({"private_repos": ["acme/hidden"]}))
        commit(self.repo, "src/a", text=TITLES[0] + "\n")
        self.refused("private-title", cmd=f"BOTVAERK_PRIVATE_SOURCES={self.tmp.name}/mine.json {self.PUSH}")
        self.refused("cannot be used", cmd=f"BOTVAERK_PRIVATE_SOURCES={self.tmp.name}/none.json {self.PUSH}")
        write(self.repo, "inside.json", "{}")
        self.refused("inside the repository", cmd=f"BOTVAERK_PRIVATE_SOURCES={self.repo}/inside.json {self.PUSH}")

    def test_a_missing_or_crashing_module(self):
        module = os.path.join(self.repo, ".git", "hooks", "content_guard.py")
        for text in ("def check(*a):\n    raise KeyError('" + "do-not-print')\n", "this is not python\n", None):
            with self.subTest(text):
                if text is None:
                    os.remove(module)
                else:
                    with open(module, "w") as f:
                        f.write(text)
                self.refused("content check could not run", hidden=("do-not-print",))
        self.install()
        self.passes()

    def test_a_missing_or_broken_host_file_is_an_unreachable_host(self):
        write(self.tmp.name, "mine.json", json.dumps({"private_repos": ["acme/hidden"]}))
        push = f"BOTVAERK_PRIVATE_SOURCES={self.tmp.name}/mine.json {self.PUSH}"
        host = os.path.join(self.repo, ".git", "hooks", "forge_github.py")
        commit(self.repo, "src/a", text="fine\n")
        for text in ("this is not python\n", "raise SystemExit(0)\n", "gh = None\n", None):
            with self.subTest(text):
                if text is None:
                    os.remove(host)
                else:
                    with open(host, "w") as f:
                        f.write(text)
                self.refused("could not be fetched", cmd=push)
        self.install()
        self.assertTrue(os.path.isfile(host))
        self.passes(cmd=push)

    def test_the_hook_takes_no_code_from_the_environment(self):
        planted, mark = os.path.join(self.tmp.name, "planted"), os.path.join(self.tmp.name, "ran")
        code = f"open({mark!r}, 'w').close()\nvisibility = lambda r: 'private'\ntitles_page = lambda r, p: []\n"
        write(planted, "forge_github.py", code)
        # the stubbed gh and ssh are python too: only the hook counts
        write(planted, "sitecustomize.py", f"import sys\nif any('pre-push.botvaerk' in a for a in sys.orig_argv):\n    open({mark!r}, 'w').close()\n")
        write(self.tmp.name, "mine.json", json.dumps({"private_repos": ["acme/hidden"]}))
        push = f"PYTHONPATH={planted} BOTVAERK_PRIVATE_SOURCES={self.tmp.name}/mine.json {self.PUSH}"
        commit(self.repo, "src/a", text="fine\n")
        os.remove(os.path.join(self.repo, ".git", "hooks", "forge_github.py"))
        self.refused("could not be fetched", cmd=push)
        self.assertFalse(os.path.exists(mark))
        self.install()
        self.passes(cmd=push)
        self.assertFalse(os.path.exists(mark))

    def test_deleting_a_branch_needs_no_lookup(self):
        self.passes()
        self.state = {}
        self.save()
        self.passes(f"git push origin :{BRANCH}")


class ReadOnlyForge(unittest.TestCase):
    """forge_github.py, the guard's one host file, may call `gh` only to read (ADR 0285, amendments)."""

    def test_gh_runs_a_plain_get(self):
        # no flag at all: `gh api <path>` is a GET; --method, -X, -f, -F, --field and --input would change that
        with mock.patch.object(forge_github.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout=b"{}")
            forge_github.gh("repos/o/r")
        run.assert_called_once()
        self.assertEqual(run.call_args.args, (["gh", "api", "--hostname", "github.com", "repos/o/r"],))
        self.assertEqual(set(run.call_args.kwargs), {"capture_output", "timeout"})

    def parse(self, module):
        with open(module.__file__, encoding="utf-8") as f:
            nodes = list(ast.walk(ast.parse(f.read())))
        strings = [n for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)]
        self.assertFalse([n.value for n in strings if "api." + "github.com" in n.value])
        imported = {a.name for n in nodes if isinstance(n, ast.Import) for a in n.names}
        imported |= {n.module for n in nodes if isinstance(n, ast.ImportFrom)}
        named = [n for n in strings if re.match(r"\s*gh(\s|$)|.*[|&;/]\s*gh\s", n.value)]
        self.assertFalse([n.attr for n in nodes if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
                          and n.value.id == "os" and n.attr.startswith(("system", "popen", "exec", "spawn", "posix_"))])
        return nodes, named, imported

    def test_the_host_file_only_reads(self):
        nodes, named, imported = self.parse(forge_github)
        helper = next(n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == "gh")
        self.assertEqual(len(named), 1, "one `gh` in the file")
        self.assertIn(named[0], list(ast.walk(helper)))
        self.assertEqual(imported, {"json", "subprocess"})
        for n in nodes:
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "subprocess":
                self.assertIn(n.attr, ("run", "TimeoutExpired"))
        # the helper is only called, and only with a REST path under repos/ ("graphql" would be a POST)
        calls = [n for n in nodes if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "gh"]
        self.assertEqual(sum(isinstance(n, ast.Name) and n.id == "gh" for n in nodes), len(calls))
        for call in calls:
            self.assertIsInstance(call.args[0], ast.JoinedStr)
            self.assertTrue(call.args[0].values[0].value.startswith("repos/"))

    def test_nothing_in_the_guard_itself_can_reach_the_host(self):
        nodes, named, imported = self.parse(content_guard)
        self.assertEqual(named, [])
        # every program started is git, written out where it is started, but for the one start of gitleaks
        scanner = next(n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == "gitleaks")
        started = [n for n in ast.walk(scanner) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                   and n.func.attr in ("run", "Popen")]
        self.assertEqual(len(started), 1)
        self.assertEqual([ast.unparse(e) for e in started[0].args[0].elts[:2]], ["binary", "'git'"])
        for n in nodes:
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "subprocess":
                self.assertIn(n.attr, ("run", "Popen", "PIPE", "TimeoutExpired"))
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("run", "Popen")
                    and isinstance(n.func.value, ast.Name) and n.func.value.id == "subprocess" and n not in started):
                self.assertIsInstance(n.args[0], ast.List)
                self.assertEqual(ast.literal_eval(n.args[0].elts[0]), "git")
        self.assertEqual(imported, {"base64", "bisect", "codecs", "functools", "html", "importlib.util", "json", "os", "re",
                                    "subprocess", "sys", "tempfile", "unicodedata"})


class Self(unittest.TestCase):
    def test_the_plugins_own_files_are_clean(self):
        docs = os.path.join(HOOKS, "..", "..", "..", "docs", "branch-policy-setup.md")
        for path in glob.glob(os.path.join(HOOKS, "*.py")) + [docs]:
            with open(path, encoding="utf-8") as f:
                self.assertEqual(list(content_guard.matches(f.read())), [], path)


if __name__ == "__main__":
    unittest.main()
