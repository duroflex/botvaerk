"""Content check of botvaerk-guard: refuse a push that would publish secrets or personal data. stdlib only.

prepush.py calls check() after its own rules, in the same repos (those with `.botvaerk/root-files.json`); install.py
copies both files to the hooks directory. It reads what the push adds to the target: the lines every new commit adds
(not only the net diff), merge resolutions, file paths, commit and tag messages, author lines and new ref names.

  everywhere          private keys, common token prefixes, assigned secrets, passwords in URLs, Danish CPR numbers
  public destination  also e-mail addresses, Danish phone numbers, binary files, titles of issues and PRs of private
                      repos, and the extra terms of the local config

gitleaks, when installed, also reads the pushed commits, with the config and ignores of the remote default branch only.

Every rule reads the text through normalise() (the secret and data rules also read it as written).
A finding names rule, commit, file and line, never the matched text. Titles are held in memory only. Anything that
keeps the check from running refuses the push. Limits: docs/branch-policy-setup.md, "Content check".
"""
import base64
import bisect
import codecs
import functools
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import unicodedata

ALLOWFILE = ".botvaerk/content-allow.json"
SOURCES_ENV = "BOTVAERK_PRIVATE_SOURCES"
SOURCES_DEFAULT = ("botvaerk-guard", "private.json")  # under $XDG_CONFIG_HOME, else ~/.config
MAX_BLOB = 20 * 1024 * 1024
MAX_PAGES = 300  # of 100 issues and PRs each
MAX_SHOWN = 50
GITLEAKS_DIRS = ("~/.local/bin", "/usr/local/bin")  # searched after PATH
GITLEAKS_TIMEOUT = 600  # seconds for each batch
GITLEAKS_BATCH = 500  # commits; one argument of a command line holds only so much
WRAP = 5  # lines around an added line in which a title may continue

# A title is matched only when it says something: MIN_WORDS words, MIN_CHARS letters and digits in them, and at least
# one word that is not in GENERIC.
MIN_WORDS, MIN_CHARS = 3, 15
GENERIC = frozenset("""a add added adds and bug bump change changelog changes chore ci cleanup code commit config delete
dependencies dependency doc docs documentation feat feature file files fix fixed fixes for from improve in initial into
main master md merge new of on pr readme refactor release remove removed revert some style test tests the to typo up
update updated updates version with wip""".split())

# Rules an entry of the allow file may name. Private titles and terms are deliberately not among them.
ALLOWABLE = frozenset({"private-key", "token", "assigned-secret", "url-password", "cpr", "email", "phone", "binary",
                       "too-large"})


class Error(Exception):
    """Why the check cannot run. The message must be safe to print."""


# ---------------------------------------------------------------- normalising

def _windows(error):
    """Bytes that are not UTF-8, read as Windows-1252, else Latin-1."""
    bad = error.object[error.start:error.end]
    return "".join(bytes([b]).decode("cp1252", "ignore") or chr(b) for b in bad), error.end


codecs.register_error("botvaerk-windows", _windows)


def as_text(raw):
    """Bytes as text: UTF-8, and Windows-1252 or Latin-1 where they are not."""
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        raw = raw[2:]
    return raw.decode("utf-8", "botvaerk-windows")


# runs of \xXX or \ooo bytes, \uXXXX, \UXXXXXXXX, one-letter and punctuation (also Markdown) escapes
ESCAPE = re.compile(r"""((?:\\x[0-9a-fA-F]{2}|\\[0-3][0-7]{2})+)|\\u([0-9a-fA-F]{4})|"""
                    r"""\\U(000[0-9a-fA-F]{5}|0010[0-9a-fA-F]{4})|\\([nrtbf]|[!-/:-@\[-`{-~])""")
BYTE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|([0-7]{3}))")
PERCENT = re.compile(r"(?:%[0-9a-fA-F]{2})+")
ODD = re.compile(r"[^ -~]")  # everything but printable ASCII
ROUNDS = 16  # of decoding one inside another
# not of category Cf, yet they show as nothing
INVISIBLE = frozenset([0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0, *range(0xFE00, 0xFE10),
                       *range(0xE0100, 0xE01F0)])
MORE_DASHES = frozenset([0x02D7, 0x2043, 0x2212, 0x2796])  # not of category Pd


def _escape(m):
    run, short, long, letter = m.groups()
    if run:
        return as_text(bytes(int(h, 16) if h else int(o, 8) for h, o in BYTE.findall(run)))
    if letter:
        return "\n" if letter in "nr" else " " if letter in "tbf" else letter
    return chr(int(short or long, 16))


@functools.lru_cache(maxsize=4096)
def _plain_char(c):
    if c in "\r\n":
        return "\n"
    if c.isspace() or c == "\u2800":  # the blank Braille pattern
        return " "
    kind = unicodedata.category(c)
    if kind in ("Cc", "Cf") or ord(c) in INVISIBLE:
        return ""
    return "-" if kind == "Pd" or ord(c) in MORE_DASHES else c


def normalise(text):
    """`text` as a reader sees it, which is what every rule and title is matched on: backslash (Python, JSON) escapes,
    HTML entities and %XX resolved, however they are nested; compatibility forms (NFKC) folded; invisible and control
    characters gone (so also the NULs of UTF-16); every dash a "-" and every space a " ". A line stays one entry, but
    an escaped line break in it becomes a real one."""
    for _ in range(ROUNDS):
        new = text
        if "\\" in new:
            new = ESCAPE.sub(_escape, new)
        if "&" in new:
            new = html.unescape(new)
        if "%" in new:
            new = PERCENT.sub(lambda m: as_text(bytes.fromhex(m.group().replace("%", ""))), new)
        if not new.isascii():
            # join \ud83d\ude00 style pairs; a lone half is replaced
            new = new.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
            new = unicodedata.normalize("NFKC", new)
        new = ODD.sub(lambda m: _plain_char(m.group()), new)
        if new == text:
            break
        text = new
    return text


# ---------------------------------------------------------------- text rules

# a value is left alone when it says it is made up, or is nothing but slots to be filled in
MADE_UP = re.compile(r"example|dummy|fake|changeme|change[-_]me|placeholder|redacted|xxxx|^your[-_]|not[-_]a[-_]real|"
                     r"^\.\.\.|\.\.\.$", re.I)
SLOT = (r"(?:\$\{\{[^{}]*\}\}|\$\{[^{}]*\}|\$\([^()]*\)|\$[A-Za-z_]\w*|<[^<>]*>|\{\{[^{}]*\}\}|\{[\w.\[\]:!]*\}|"
        r"%\(\w+\)s|%\w+%|%s|\*{3,})")
ONLY_SLOTS = re.compile(rf"(?:[-_.:/@=+,]*{SLOT})+[-_.:/@=+,]*")


def placeholder(value):
    return bool(MADE_UP.search(value) or ONLY_SLOTS.fullmatch(value))


SECRETS = [
    ("token", re.compile(r"""aws_secret_access_key["']?[ \t]*[:=][ \t]*["']?[A-Za-z0-9/+]{40}(?![A-Za-z0-9/+])""", re.I)),
    ("private-key", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|PuTTY-User-Key-File-\d|"
                               r"AGE-SECRET-KEY-1[0-9A-Z]{58}")),
    ("token", re.compile(
        r"(?<![A-Za-z0-9])(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,}|glpat-[A-Za-z0-9_-]{20,}|"
        r"(?:AKIA|ASIA)[0-9A-Z]{16}(?![0-9A-Z])|xox[abposr]-[A-Za-z0-9-]{10,}|xapp-\d-[A-Za-z0-9-]{10,}|"
        r"tskey-(?:auth|api|client|scim|webhook)-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|"
        r"sk-(?:ant-|proj-|svcacct-)[A-Za-z0-9_-]{20,}|sk-[A-Za-z0-9]{32,}|[sr]k_live_[A-Za-z0-9]{16,}|"
        r"npm_[A-Za-z0-9]{36}|pypi-AgEIcHlwaS[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{30,}|"
        r"SG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})")),
]
# formats that documentation writes out in full; the group is the random part, left alone when it is made up
SERVICES = [re.compile(p) for p in (
    r"(?<![A-Za-z0-9])do[opr]_v1_([a-f0-9]{64})(?![A-Za-z0-9])",  # DigitalOcean
    r"(?<![A-Za-z0-9])shp(?:at|ca|pa|ss)_([a-fA-F0-9]{32})(?![A-Za-z0-9])",  # Shopify
    r"(?<![A-Za-z0-9])SK([0-9a-fA-F]{32})(?![A-Za-z0-9])",  # Twilio API key
    r"(?<!\d)\d{8,10}:(A[A-Za-z0-9_-]{34})(?![A-Za-z0-9_-])",  # Telegram bot, also as /bot<token>
    r"hooks\.slack\.com/services/T[A-Z0-9]{6,}/B[A-Z0-9]{6,}/([A-Za-z0-9]{20,})",
    r"hooks\.slack\.com/(?:workflows|triggers)/T[A-Z0-9]{6,}/[A-Za-z0-9]+/(?:[0-9]+/)?([A-Za-z0-9]{20,})",
    r"discord(?:app)?\.com/api(?:/v\d+)?/webhooks/\d{17,20}/([A-Za-z0-9_-]{60,})",
)]
# Authorization: Bearer x, "Authorization": "Basic x", headers["Authorization"] = "Bearer x", ("Authorization", "..."),
# 'Authorization' => 'Bearer x' (PHP, Ruby)
AUTH = re.compile(r"""authorization["'`]?\]?[ \t]*(?:=>|[:=,])[ \t]*(?:[rbf]{1,2}(?=["']))?["'`]?"""
                  r"""(bearer|basic)[ \t]+([A-Za-z0-9._~+/=-]{8,})""", re.I)
PEM_BASE64 = re.compile(r"LS0tLS1CRUdJTi[A-Za-z0-9+/]{30,}")  # "-----BEGIN " as base64, e.g. in a kubeconfig

KEYWORD = r"(?:password|passwd|pwd|secret|api[-_]?key|access[-_]?key|private[-_]?key|signing[-_]?key|token)"
# an unquoted value: no quote, call, index, path or attribute, and not starting like a reference or a YAML marker
VALUE = r"""([^\s"'`$<{(\[./|>&*%][^\s"'`(\[./]{7,199})"""
# each pattern holds the value in its last group
ASSIGNED = [
    # name = "value", name: "value", env["name"] = "value", name: str = "value"
    re.compile(KEYWORD + r"""[A-Za-z0-9_-]{0,40}["'`]?\]?"""
               r"(?:[ \t]*:[ \t]*[A-Za-z_][\w.\[\]]{0,30}(?:[ \t]*\|[ \t]*[\w.]{1,30}){0,3}(?=[ \t]*=))?"
               r"""[ \t]*(?::=|=>|[:=])[ \t]*(?:[rbf]{1,2}(?=["']))?(["'`])((?:\\.|(?!\1)[^\n\\]){8,200})\1""", re.I),
    # name: value or NAME=value on a line of its own, also after comment, quote and list marks; a comment may follow
    re.compile(r"^[ \t]*(?:(?:#+(?!#)|//+(?!/)|>|(?:[-*]|\d{1,3}\.)(?=[ \t]))[ \t]*){0,4}(?:export[ \t]+)?[A-Za-z0-9_-]{0,60}?" + KEYWORD +
               r"[A-Za-z0-9_-]{0,40}[ \t]*[:=][ \t]*" + VALUE + r"(?=[ \t]*\r?$|[ \t]+(?:#|//))", re.I | re.M),
    # NAME_TOKEN=value anywhere in a line, as in `NAME_TOKEN=value command`
    re.compile(r"(?<![A-Za-z0-9_])[A-Z0-9_]{0,60}?(?:PASSWORD|PASSWD|PWD|SECRET|API_?KEY|ACCESS_?KEY|PRIVATE_?KEY|"
               r"""SIGNING_?KEY|TOKEN)[A-Z0-9_]{0,40}=""" + VALUE + r"""(?=[\s;&|)"'`,]|$)""", re.M),
    # --password value, --api-token=value
    re.compile(r"(?<![\w-])--?(?:[A-Za-z0-9]{1,20}-){0,4}(?:password|passwd|pwd|secret|token|api-?key|access-key|"
               r"""private-key|signing-?key)(?:[ \t]+|=)(["']?)([^\s"'$<{(\[./-][^\s"']{7,199})\1(?![^\s"';&|)`,])""", re.I),
    # **Password:** value
    re.compile(r"(\*\*|__)[^*\n]{0,40}?" + KEYWORD + r"""[^*\n]{0,30}?(?::[ \t]*\1|\1[ \t]*:)[ \t]*[`"']?"""
               r"""([^\s`"']{8,200})""", re.I),
]
PLAIN_WORDS = ("password", "pass", "token", "secret")  # stand-ins in an example login
URLPASS = re.compile(r"(?<![a-z0-9+.-])[a-z][a-z0-9+.-]{1,20}://[^\s:/@'\"]{1,100}:([^\s/@'\"]{3,200})@[A-Za-z0-9\[]")


def secretish(value):
    return (not placeholder(value) and not any(c.isspace() for c in value)
            and any(c.isdigit() for c in value) and any(c.isalpha() for c in value))


# what a signing key setting may name openly: a GPG key id or fingerprint, or a key file
SIGNING = re.compile(r"signing[-_]?key", re.I)
KEY_REFERENCE = re.compile(r"(?:0x)?(?:[0-9A-F]{16}|[0-9A-F]{40})!?|(?:~|\.{1,2})?/.*\.(?:pub|pem|key|asc|gpg)")


def made_up(value):
    return placeholder(value) or len(set(value)) == 1


def auth_secret(scheme, value):
    """Whether the value of an Authorization header is a credential."""
    if scheme.lower() == "bearer":
        return len(value) >= 16 and secretish(value)
    try:  # Basic: base64 of user:password
        _, colon, password = base64.b64decode(value, validate=True).decode().partition(":")
    except ValueError:
        return False
    return (bool(colon) and len(password) >= 3 and password.isprintable() and not any(c.isspace() for c in password)
            and not made_up(password) and password.lower() not in PLAIN_WORDS)


def private_key_base64(value):
    head = value[:80]
    return b"PRIVATE KEY" in base64.b64decode(head[:len(head) // 4 * 4])


# on normalised text, where every dash is "-" and every space " "
CPR_SEP = "(?: {0,2}- {0,2}| )"
CPR = [re.compile(rf"(?<!\d)(?<!\d-)(\d{{6}}){CPR_SEP}\d{{4}}(?!\d)(?!-\d)(?!-[0-9a-f]{{4}}-)"),
       re.compile(r"(?<![0-9A-Za-z./#_-])(\d{6})\d{4}(?![0-9A-Za-z_])"),
       re.compile(rf"cpr[^\d\n]{{0,20}}(\d{{6}}){CPR_SEP}?\d{{4}}(?!\d)", re.I)]


# in a file or ref name, where _ and - join everything ("fix-2-<number>"), any such group counts
NAME_CPR = re.compile(rf"(?<!\d)(\d{{6}})(?:{CPR_SEP}|_)?\d{{4}}(?!\d)")


def is_date(ddmmyy):
    day, month = int(ddmmyy[:2]), int(ddmmyy[2:4])
    return 1 <= month <= 12 and 1 <= day <= (31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)[month - 1]


EMAIL = re.compile(r"(?<![\w.%+-])([\w.%+-]{1,64})@((?:[\w-]{1,63}\.){1,8}[^\W\d_]{2,24})(?![\w-])")
NOT_A_DOMAIN = ("png", "jpg", "jpeg", "gif", "svg", "webp", "js", "mjs", "ts", "tsx", "py", "md", "json", "yml",
                "yaml", "css", "html")


def real_address(local, domain):
    local, domain = local.lower(), domain.lower()
    labels = domain.split(".")
    return not (labels[-1] in ("example", "test", "invalid", "localhost") + NOT_A_DOMAIN
                or labels[-2] == "example"
                or "noreply" in local or "no-reply" in local or domain == "users.noreply.github.com"
                or (local == "git" and domain in ("github.com", "gitlab.com", "bitbucket.org", "ssh.github.com")))


PHONE = [re.compile(r"(?<![\w+])\(?(?:\+45|0045)\)?(?:[ .-]?\d){8}(?!\d)"),
         re.compile(r"(?<![\d.,:-])(?<!\d )[2-9]\d(?: \d\d){3}(?! ?\d)(?![.,:-]\d)"),
         re.compile(r"(?<![A-Za-z])(?:tlf|telefon|mobil|phone|tel|mob)(?:\.?[ -]?(?:nr|nummer|no|number))?(?![A-Za-z])"
                    r"[^\d\n]{0,10}(?<!\d)\d(?: ?\d){7}(?! ?\d)", re.I)]


def matches(text, public):
    """(rule, offset) for every hit in `text`, which may hold many lines."""
    for rule, pattern in SECRETS:
        for m in pattern.finditer(text):
            yield rule, m.start()
    for pattern in SERVICES:
        for m in pattern.finditer(text):
            if not made_up(m.group(1)):
                yield "token", m.start()
    for m in AUTH.finditer(text):
        if auth_secret(m.group(1), m.group(2)):
            yield "assigned-secret", m.start(2)
    for m in PEM_BASE64.finditer(text):
        if private_key_base64(m.group()):
            yield "private-key", m.start()
    for pattern in ASSIGNED:
        for m in pattern.finditer(text):
            value = m.group(pattern.groups)
            if secretish(value) and not (KEY_REFERENCE.fullmatch(value) and
                                         SIGNING.search(text, m.start(), m.start(pattern.groups))):
                yield "assigned-secret", m.start(pattern.groups)
    for m in URLPASS.finditer(text):
        if not placeholder(m.group(1)) and m.group(1).lower() not in PLAIN_WORDS:
            yield "url-password", m.start()
    for pattern in CPR:
        for m in pattern.finditer(text):
            if is_date(m.group(1)):
                yield "cpr", m.start(1)
    if not public:
        return
    if "@" in text:
        for m in EMAIL.finditer(text):
            if real_address(m.group(1), m.group(2)):
                yield "email", m.start()
    for pattern in PHONE:
        for m in pattern.finditer(text):
            yield "phone", m.start()


# ---------------------------------------------------------------- titles and terms

WORD = re.compile(r"[^\W_]+")


def words(text):
    """The words of normalised text: case, spacing and punctuation do not count."""
    return WORD.findall(text.casefold())


def meaningful(title):
    return len(title) >= MIN_WORDS and sum(map(len, title)) >= MIN_CHARS and not GENERIC.issuperset(title)


class Terms:
    def __init__(self):
        self.index = {}  # first word -> {(words, rule)}

    def add(self, term, rule):
        self.index.setdefault(term[0], set()).add((tuple(term), rule))

    def find(self, lines, wanted=None):
        """(rule, line number, words) for every term in `lines` [(number, text)] that touches a line in `wanted`."""
        tokens, numbers = [], []
        for number, text in lines:
            found = words(text)
            tokens += found
            numbers += [number] * len(found)
        if self.index.keys().isdisjoint(tokens):
            return
        for i, token in enumerate(tokens):
            for term, rule in self.index.get(token, ()):
                if tuple(tokens[i:i + len(term)]) == term:
                    span = numbers[i:i + len(term)]
                    hit = next((n for n in span if wanted is None or n in wanted), None)
                    if hit is not None:
                        yield rule, hit, term


# ---------------------------------------------------------------- git and gh

class Git:
    def __init__(self):
        self.env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1")
        self.batch = None
        self.sizer = None

    def run(self, *args, stdin=None, cwd=None, env=None, ok=(0,)):
        try:
            r = subprocess.run(["git", *args], cwd=cwd, env=env or self.env, capture_output=True, input=stdin,
                               timeout=600)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise Error(f"git did not run ({type(e).__name__})")
        if r.returncode not in ok:
            raise Error(f"git {args[0]} failed")
        return r.stdout

    def cat(self, flag):
        return subprocess.Popen(["git", "cat-file", flag], env=self.env, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE)

    @staticmethod
    def ask(process, sha):
        process.stdin.write(sha.encode() + b"\n")
        process.stdin.flush()
        head = process.stdout.readline().split()
        if len(head) != 3:
            raise Error(f"git object {sha[:12]} is missing or unreadable")
        return head[1].decode(), int(head[2])

    def size(self, sha):
        self.sizer = self.sizer or self.cat("--batch-check")
        return self.ask(self.sizer, sha)

    def object(self, sha):
        """(type, bytes)"""
        self.batch = self.batch or self.cat("--batch")
        kind, size = self.ask(self.batch, sha)
        data = self.batch.stdout.read(size + 1)
        if len(data) != size + 1:
            raise Error(f"git object {sha[:12]} could not be read in full")
        return kind, data[:-1]

    def close(self):
        for process in (self.batch, self.sizer):
            if process:
                process.stdin.close()
                process.stdout.close()
                process.wait(timeout=30)


def gh(path):
    """Parsed answer of `gh api <path>` from github.com; None when it fails in any way."""
    try:
        r = subprocess.run(["gh", "api", "--hostname", "github.com", path], capture_output=True, timeout=30)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return None


NAME = r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?"
GITHUB = re.compile(r"(?:(?:https?|ssh|git)://(?:[^/@]*@)?(?:ssh\.|www\.)?github\.com(?::\d+)?/|"
                    r"(?:[^/@:]+@)?github\.com:/?)" + NAME, re.I)
# a clone made through a local git proxy; trusted only to find private sources, never to call a destination private
PROXIED = re.compile(r"https?://(?:[^/@]*@)?(?:127\.0\.0\.1|localhost)(?::\d+)?/git/" + NAME, re.I)


def slug(url, proxied=False):
    m = GITHUB.fullmatch(url) or (PROXIED.fullmatch(url) if proxied else None)
    return f"{m.group(1)}/{m.group(2)}".lower() if m and ".." not in m.groups() else None


def visibility(repo):
    """'private', 'public' or None (the lookup failed). 'internal' counts as public."""
    data = gh(f"repos/{repo}")
    if not isinstance(data, dict) or not isinstance(data.get("private"), bool):
        return None
    return "private" if data["private"] and data.get("visibility", "private") == "private" else "public"


def titles(repo, what):
    """Titles of all issues and PRs of `repo`, as word tuples."""
    found = []
    for page in range(1, MAX_PAGES + 1):
        data = gh(f"repos/{repo}/issues?state=all&per_page=100&page={page}")
        if not isinstance(data, list) or not all(isinstance(i, dict) and isinstance(i.get("title"), str) for i in data):
            raise Error(f"the issue and PR titles of {what} could not be fetched")
        if not data:
            return found
        found += [tuple(words(normalise(i["title"]))) for i in data]
    raise Error(f"{what} has more issues and PRs than can be fetched, so the list would be cut short")


# ---------------------------------------------------------------- private sources

def sources_file(top):
    """(private repos, extra terms) of the local config."""
    path = os.environ.get(SOURCES_ENV)
    if not path:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
        path = os.path.join(base, *SOURCES_DEFAULT)
        if not os.path.lexists(path):
            return [], []
    if top and os.path.realpath(path).startswith(os.path.realpath(top) + os.sep):
        raise Error("the private sources file is inside the repository being pushed; move it outside")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or set(data) - {"private_repos", "extra_terms"}:
            raise ValueError
        repos, terms = data.get("private_repos", []), data.get("extra_terms", [])
        if not all(isinstance(x, list) and all(isinstance(v, str) for v in x) for x in (repos, terms)):
            raise ValueError
        if not all(re.fullmatch(NAME, r) for r in repos) or not all(words(normalise(t)) for t in terms):
            raise ValueError
    except (OSError, ValueError, RecursionError) as e:
        raise Error(f"the private sources file {path} cannot be used ({type(e).__name__}); it must be "
                    '{"private_repos": ["owner/repo"], "extra_terms": ["..."]}')
    return [r.lower() for r in repos], terms


def nearby_clones(git, top):
    """{owner/repo: clone folder} for the clones beside the pushed repo and in the session folder."""
    # git sets GIT_DIR and friends for hooks; they would make every folder answer as the pushed repo
    env = {k: v for k, v in git.env.items() if not k.startswith("GIT_")}
    common = git.run("rev-parse", "--git-common-dir").decode(errors="surrogateescape").strip()
    common = os.path.realpath(common)
    roots = [os.path.dirname(top) if top else None, os.path.dirname(os.path.dirname(common)),
             os.environ.get("CLAUDE_PROJECT_DIR")]
    found = {}
    for root in dict.fromkeys(filter(None, roots)):
        try:
            with os.scandir(root) as entries:
                folders = [root] + sorted(e.path for e in entries)
        except OSError:
            continue
        for folder in folders:
            if not os.path.exists(os.path.join(folder, ".git")):
                continue
            out = git.run("-c", "safe.directory=*", "-C", folder, "config", "--get-regexp",
                          r"^remote\..*\.(push)?url$", env=env, ok=(0, 1))
            for line in out.decode(errors="replace").splitlines():
                repo = slug(line.partition(" ")[2], proxied=True)
                if repo:
                    found.setdefault(repo, folder)
    return found


def private_terms(git, top, target):
    """The Terms that must not reach a public destination."""
    repos, extra = sources_file(top)
    terms = Terms()
    for term in extra:
        terms.add(words(normalise(term)), "private-term")
    sources = {r: f"private repo number {i} of the private sources file" for i, r in enumerate(repos, 1)}
    for repo, folder in nearby_clones(git, top).items():
        if repo == target or repo in sources:
            continue
        seen = visibility(repo)
        if seen is None:
            raise Error(f"the visibility of the repo cloned in {folder} could not be looked up (gh api)")
        if seen == "private":
            sources[repo] = f"the private repo cloned in {folder}"
    for repo, what in sources.items():
        if repo != target:
            for title in titles(repo, what):
                if meaningful(title):
                    terms.add(title, "private-title")
    return terms


# ---------------------------------------------------------------- allow file

def allowances(text):
    """{(rule, path, blob)} and {(rule, None, commit)} from the committed allow file."""
    if text is None:
        return set()
    try:
        data = json.loads(text)
        if set(data) != {"allow"} or not isinstance(data["allow"], list):
            raise ValueError
        found = set()
        for entry in data["allow"]:
            keys = set(entry) - {"reason"}
            if keys == {"rule", "path", "blob"}:
                rule, path, sha = entry["rule"], entry["path"], entry["blob"]
            elif keys == {"rule", "commit"}:
                rule, path, sha = entry["rule"], None, entry["commit"]
            else:
                raise ValueError
            if rule not in ALLOWABLE or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) or \
                    not (path is None or isinstance(path, str)):
                raise ValueError
            found.add((rule, path, sha))
        return found
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise Error(f'{ALLOWFILE} is not valid; it must be {{"allow": [...]}} with entries '
                    '{"rule", "path", "blob"} or {"rule", "commit"}, full object ids, and a rule out of '
                    + ", ".join(sorted(ALLOWABLE)))


# ---------------------------------------------------------------- gitleaks

def find_gitleaks():
    """The gitleaks program, or None. Relative PATH entries are skipped: they could name a file of the pushed repo."""
    folders = os.environ.get("PATH", "").split(os.pathsep) + [os.path.expanduser(d) for d in GITLEAKS_DIRS]
    for folder in folders:
        path = os.path.join(folder, "gitleaks")
        if os.path.isabs(path) and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def gitleaks(binary, git_dir, commits, config, ignore):
    """[(rule, commit, file, first line, last line)] of what gitleaks finds in the diffs of `commits` (ids).

    `config` and `ignore` are the texts of .gitleaks.toml and .gitleaksignore on the remote default branch, or None.
    gitleaks reads both from the folder it scans, so it is given an empty one that only points at the repository:
    nothing in the working tree or the pushed commits can switch it off. A merge is compared with each parent."""
    # git's variables for hooks would point gitleaks' git elsewhere
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "GITLEAKS_")) or
           k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_OBJECT_DIRECTORY",
                 "GIT_ALTERNATE_OBJECT_DIRECTORIES")}
    # no rename limit: git's warning about it counts as an error below
    env.update(GIT_NO_REPLACE_OBJECTS="1", GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="diff.renameLimit",
               GIT_CONFIG_VALUE_0="0")
    # gitleaks parses the text of `git log -p`, so no setting of the user may change it: a format.pretty can make it
    # read over a secret without a word. --text: .gitattributes cannot hide a file as binary
    options = ("--no-walk=unsorted --root --diff-merges=separate --text --no-textconv --no-ext-diff --no-color "
               "--no-show-signature --src-prefix=a/ --dst-prefix=b/ --format=medium --no-abbrev-commit --date=default "
               "--encoding=UTF-8 --no-decorate --no-mailmap --no-relative --submodule=short "
               "--inter-hunk-context=0 -O/dev/null")
    found = []
    with tempfile.TemporaryDirectory(prefix="botvaerk-gitleaks-") as folder:
        for name, text in ((".git", f"gitdir: {git_dir}\n"),
                           (".gitleaks.toml", "[extend]\nuseDefault = true\n" if config is None else config),
                           (".gitleaksignore", ignore or "")):
            with open(os.path.join(folder, name), "w", encoding="utf-8", errors="surrogateescape") as f:
                f.write(text)
        for start in range(0, len(commits), GITLEAKS_BATCH):
            batch = commits[start:start + GITLEAKS_BATCH]
            try:
                r = subprocess.run(
                    [binary, "git", "--config", os.path.join(folder, ".gitleaks.toml"),
                     "--gitleaks-ignore-path", folder, "--ignore-gitleaks-allow", "--redact", "--no-banner",
                     "--no-color", "--exit-code", "3", "--report-format", "json", "--report-path", "-",
                     "--log-opts", f"{options} {' '.join(batch)}", folder],
                    cwd=folder, env=env, input=b"", capture_output=True, timeout=GITLEAKS_TIMEOUT)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise Error(f"gitleaks ({binary}) did not run to the end ({type(e).__name__})")
            # it exits 0 with an empty report when its git fails, and says so only in the log; the log and the
            # report are never printed, as they can quote what was read
            if r.returncode not in (0, 3) or re.search(rb"(?m)^\S+ (?:ERR|FTL) ", r.stderr):
                raise Error(f"gitleaks ({binary}) failed (exit {r.returncode}); run it by hand to see why")
            try:
                report = [(x["RuleID"], x["Commit"], x["File"], x["StartLine"], x["EndLine"])
                          for x in json.loads(r.stdout)]
                if bool(report) != (r.returncode == 3) or not all(
                        list(map(type, x)) == [str, str, str, int, int] and x[1] in batch for x in report):
                    raise ValueError
            except (ValueError, TypeError, KeyError, RecursionError):
                raise Error(f"the report of gitleaks ({binary}) cannot be read")
            found += report
    return found


NO_GITLEAKS = """
!!! botvaerk-guard: WARNING: gitleaks is NOT installed !!!
!!! Looked on PATH and in {dirs}.
!!! This push was checked ONLY with the guard's own built-in patterns; the gitleaks scan did NOT run.
!!! Install gitleaks (https://github.com/gitleaks/gitleaks) to get both scans.
"""


# ---------------------------------------------------------------- the scan

class Scan:
    def __init__(self, git, public, terms):
        self.git, self.public, self.terms = git, public, terms
        self.findings = []  # (rule, object id, what, path, blob, line, matched words)
        self.seen = {}
        self.added = {}  # (commit, path) -> numbers of the lines new to every parent
        self.taken = set()  # (commit, path) a merge took from one of its parents

    def add(self, rule, sha, what, path=None, blob=None, line=0, term=None):
        self.findings.append((rule, sha, what, path, blob, line, term))

    def text(self, lines, sha, what, path=None, blob=None, context=None, public=None):
        """Judge `lines` [(number, text)]; `context` holds the lines a title may run into."""
        if not lines:
            return
        public = self.public if public is None else public
        plain = [(n, normalise(t)) for n, t in lines]
        self.judge(plain, sha, what, path, blob, public)
        if plain != lines:
            # decoding can also break a match, e.g. a %40 or \t inside a password
            self.judge(lines, sha, what, path, blob, public)
        if self.terms:
            wanted = {n for n, _ in lines}
            around = [(n, normalise(t)) for n, t in context] if context else plain
            for rule, line, term in self.terms.find(around, wanted):
                self.add(rule, sha, what, path, blob, line, term)

    def judge(self, lines, sha, what, path, blob, public):
        joined, starts, offset = "\n".join(t for _, t in lines), [], 0
        for _, t in lines:
            starts.append(offset)
            offset += len(t) + 1
        for rule, at in matches(joined, public):
            self.add(rule, sha, what, path, blob, lines[bisect.bisect_right(starts, at) - 1][0])

    def name(self, name, sha, what, path=None, blob=None):
        """A file or ref name (titles and terms match across - _ / . as they do across spaces)."""
        name = as_text(name.encode("utf-8", "surrogateescape"))
        self.text([(0, name)], sha, what, path, blob)
        if any(is_date(m.group(1)) for form in (name, normalise(name)) for m in NAME_CPR.finditer(form)):
            self.add("cpr", sha, what, path, blob)

    def blob(self, commit, path, new, olds):
        if new in olds:
            self.added[commit, path] = set()
            return  # renamed or mode change: the content is not new
        kind, size = self.git.size(new)
        if size > MAX_BLOB:
            return self.add("too-large", commit, "file", path, new)
        data = self.git.object(new)[1]
        known = set()
        for old in olds:
            if self.git.size(old)[1] <= MAX_BLOB:
                known.update(self.git.object(old)[1].split(b"\n"))
        binary = b"\0" in data or data.startswith(b"version https://git-lfs.github.com/spec/")
        if binary and self.public:
            self.add("binary", commit, "file", path, new)
        lines = data.split(b"\n")
        added = [i for i, line in enumerate(lines) if line and line not in known]
        self.added[commit, path] = {i + 1 for i in added}
        if not added:
            return

        def decode(i):
            return as_text(lines[i]).rstrip("\r")

        numbered = [(i + 1, decode(i)) for i in added]
        context = None
        if self.terms:
            near = sorted({j for i in added for j in range(max(0, i - WRAP), min(len(lines), i + WRAP + 1))})
            context = [(j + 1, decode(j)) for j in near]
        self.text(numbered, commit, "file", path, new, context)

    def commits(self, commits):
        """`commits` = [(sha, parents)]."""
        if not commits:
            return
        asked = "".join(f"{sha} {p}\n" for sha, parents in commits for p in parents or [""])
        fields = self.git.run("diff-tree", "--stdin", "-r", "-z", "-M", "--root", "--no-abbrev", "--no-ext-diff",
                              stdin=asked.replace(" \n", "\n").encode()).split(b"\0")
        changes, commit, i = {}, None, 0
        while i < len(fields):
            field = fields[i]
            i += 1
            if not field:
                continue
            if not field.startswith(b":"):
                commit = field.decode().split()[0]
                continue
            _, mode, old, new, status = field[1:].decode().split()
            step = 2 if status[0] in "RC" else 1
            path = fields[i + step - 1].decode("utf-8", "surrogateescape")
            i += step
            if status[0] != "D":
                changes.setdefault((commit, path), []).append((mode, old, new, status[0]))
        parent_count = {sha: max(1, len(parents)) for sha, parents in commits}
        for sha, _ in commits:
            self.commit_object(sha)
        for (sha, path), entries in changes.items():
            if len(entries) < parent_count[sha]:
                self.taken.add((sha, path))
                continue  # a merge took this file from one of its parents
            mode, _, new, _ = entries[0]
            if any(status in "ARC" for _, _, _, status in entries):
                self.name(path, sha, "file name", path, new)
            if mode != "160000":
                olds = [old for _, old, _, _ in entries if old.strip("0")]
                self.blob(sha, path, new, olds)

    def leaks(self, report, commits):
        """Add the findings of gitleaks(). A merge's diff with one parent also shows what another parent brought,
        so there only lines new to every parent count; a file not read here keeps its finding."""
        merges = {sha for sha, parents in commits if len(parents) > 1}
        for rule, sha, path, first, last in report:
            if sha in merges:
                added = self.added.get((sha, path))
                if (sha, path) in self.taken or (added is not None and added.isdisjoint(range(first, last + 1))):
                    continue
            self.add(f"gitleaks:{rule}", sha, "file", path, None, first)

    def message(self, data, sha, what):
        """A commit or tag object: its message (commit) and its header lines."""
        head, _, body = data.partition(b"\n\n")
        encoding = re.search(rb"^encoding (\S+)$", head, re.M)
        try:
            if encoding:
                codec = encoding.group(1).decode()
                body, head = body.decode(codec, "replace"), head.decode(codec, "replace")
            else:
                body, head = ("\n".join(map(as_text, part.split(b"\n"))) for part in (body, head))
        except LookupError:
            raise Error(f"{what} {sha[:12]} uses an unknown text encoding")
        self.text(list(enumerate(body.split("\n"), 1)), sha, f"{what} message")
        people, other, skip = [], [], False
        for line in head.split("\n"):
            key = line.split(" ", 1)[0]
            if key:
                skip = key in ("tree", "parent", "object", "type", "gpgsig", "gpgsig-sha256", "encoding")
            if skip:
                continue
            if key in ("author", "committer", "tagger"):
                people.append(re.sub(r" \d+ [+-]\d{4}$", "", line[len(key) + 1:]))
            else:
                other.append(line)  # the tag name, a merged signed tag
        # the address of an author is git's own business; secrets, CPR numbers and titles there are not
        self.text([(0, p) for p in people], sha, f"{what} author line", public=False)
        self.text([(0, o) for o in other], sha, f"{what} header")

    def commit_object(self, sha):
        self.message(self.git.object(sha)[1], sha, "commit")

    def tags(self, sha):
        for _ in range(20):
            kind, data = self.git.object(sha)
            if kind != "tag":
                return
            self.message(data, sha, "tag")
            sha = data.split(b"\n", 1)[0].split()[1].decode()
        raise Error("a tag points through too many other tags")


def show(finding, unsafe):
    rule, sha, what, path, blob, line, _ = finding
    if sha is None:
        return f"  {rule}: {what}"
    text = f"  {rule}: commit {sha[:12]}" if what.startswith(("commit", "file")) else f"  {rule}: tag {sha[:12]}"
    if path is None:
        text += f", {what}"
    elif path in unsafe:
        text += (f", file <name withheld, blob {blob[:12]}>" if blob else ", file <name withheld>") + (", in its name" if what == "file name" else "")
    else:
        shown = path if path.isprintable() else repr(path)
        text += f", file {shown}" + (", in its name" if what == "file name" else "")
    return text + (f", line {line}" if line else "")


def check(url, new_refs, refs_to_send, commits, top, allow_text, gitleaks_config=None, gitleaks_ignore=None):
    """Findings of a push to `url` as printable text, or None. `new_refs`: names the target does not have yet;
    `refs_to_send`: the object id of every ref sent; `commits`: [(sha, parents)] the target lacks. The last three
    are texts of files on the remote default branch."""
    git = Git()
    try:
        allow = allowances(allow_text)
        target = slug(url)
        public = not (target and visibility(target) == "private")
        terms = private_terms(git, top, target) if public else None
        scan = Scan(git, public, terms if terms and terms.index else None)
        for number, name in enumerate(new_refs, 1):
            scan.name(name, None, f"the name of new ref number {number} of this push")
        for sha in refs_to_send:
            scan.tags(sha)
        scan.commits(commits)
        binary = find_gitleaks()
        if not binary:
            print(NO_GITLEAKS.format(dirs=" and ".join(GITLEAKS_DIRS)), file=sys.stderr, flush=True)
        elif commits:
            git_dir = git.run("rev-parse", "--absolute-git-dir").decode(errors="surrogateescape").rstrip("\n")
            scan.leaks(gitleaks(binary, git_dir, [sha for sha, _ in commits], gitleaks_config, gitleaks_ignore),
                       commits)
        found = [f for f in scan.findings
                 if f[1] is None or (f[0], f[3], f[4] if f[3] is not None else f[1]) not in allow]
        # a title the public destination already carries (e.g. "same bug" in both repos) is not a secret
        if target and any(f[0] == "private-title" for f in found):
            try:
                published = set(titles(target, "the destination"))
            except Error:
                published = set()
            found = [f for f in found if f[0] != "private-title" or f[6] not in published]
    finally:
        git.close()
    if not found:
        return None
    unsafe = {f[3] for f in scan.findings if f[2] == "file name"}
    lines = list(dict.fromkeys(show(f, unsafe) for f in found))
    more = [f"  ... and {len(lines) - MAX_SHOWN} more"] if len(lines) > MAX_SHOWN else []
    return "\n".join(lines[:MAX_SHOWN] + more)
