"""How far the caller's pinned Botværk commits are behind Botværk `main` (#435). Warns only, never FAILs: a new commit
upstream or an API outage must not block a pull request."""
import re
import time

from .api import Result, Status

CHECK_ID = "doctor.pin-age"
TOOLKIT_REPO = "duroflex/botvaerk"
# API calls are bounded in number and in total time, so a slow API cannot use up the doctor job's time limit
MAX_PINS = 20
MAX_SECONDS = 120  # no new comparison starts after this; one call may itself take 60 s

_SHA = r"([0-9a-f]{40})(?![0-9a-zA-Z_./-])"
_PIN_RES = (
    # uses: duroflex/botvaerk[/path]@<sha>, block or flow style
    re.compile(rf"(?:^[ \t]*-?[ \t]*|[{{,][ \t]*)['\"]?uses['\"]?:[ \t]*['\"]?{TOOLKIT_REPO}(?:/[^\s@'\",}}#]*)?@{_SHA}", re.M),
    re.compile(rf"(?:^[ \t]*|[{{,][ \t]*)['\"]?toolkit_ref['\"]?:[ \t]*['\"]?{_SHA}", re.M),
)
_REPOSITORY = re.compile(rf"^([ \t]*)repository:[ \t]*['\"]?{TOOLKIT_REPO}['\"]?[ \t]*(?:#.*)?$")
_FLOW_MAP = re.compile(r"\{[^{}]*\}")
_FLOW_REPOSITORY = re.compile(rf"[{{,]\s*['\"]?repository['\"]?:\s*['\"]?{TOOLKIT_REPO}['\"]?\s*[,}}]")
_FLOW_REF = re.compile(rf"[{{,]\s*['\"]?ref['\"]?:\s*['\"]?{_SHA}")


def _checkout_refs(text):
    """SHAs given as `ref:` beside `repository: <toolkit>`, in any order within the same mapping (a `with:` block)."""
    lines, shas = text.split("\n"), []

    def inside(line, column):
        return not line.strip() or len(line) - len(line.lstrip(" ")) >= column

    for i, line in enumerate(lines):
        match = _REPOSITORY.match(line)
        if not match:
            continue
        column = len(match.group(1))
        first = last = i
        while first and inside(lines[first - 1], column):
            first -= 1
        while last + 1 < len(lines) and inside(lines[last + 1], column):
            last += 1
        ref = re.compile(rf"^[ ]{{{column}}}ref:[ \t]*['\"]?{_SHA}")
        shas += [m.group(1) for m in map(ref.match, lines[first:last + 1]) if m]
    # flow style; `${{ }}` expressions are dropped first so their braces do not split the mapping
    for block in _FLOW_MAP.findall(re.sub(r"\$\{\{.*?\}\}", "", text)):
        if _FLOW_REPOSITORY.search(block):
            shas += _FLOW_REF.findall(block)
    return shas


def find_pins(root):
    """{sha: sorted workflow paths} for every full SHA of Botværk in the workflows of the proposed tree,
    the most used first."""
    data = getattr(root, "data", root)
    pins = {}
    for path in data.list_code(".github/workflows/"):
        if not path.endswith((".yml", ".yaml")):
            continue
        text = "\n".join(l for l in (data.read(path) or "").splitlines() if not l.lstrip().startswith("#"))
        for sha in [s for pattern in _PIN_RES for s in pattern.findall(text)] + _checkout_refs(text):
            pins.setdefault(sha, set()).add(path)
    return {sha: sorted(paths) for sha, paths in sorted(pins.items(), key=lambda p: (-len(p[1]), p[0]))}


def _kept(config):
    """{sha: reason} from params."doctor.pin-age".keep, and the entries that do not count."""
    keep = config.params(CHECK_ID).get("keep", {})
    if not isinstance(keep, dict):
        return {}, [f'params."{CHECK_ID}".keep must be an object of "<40-character SHA>": "<reason>".']
    good = {s: r.strip() for s, r in keep.items() if re.fullmatch(r"[0-9a-f]{40}", s) and isinstance(r, str) and r.strip()}
    return good, [f'params."{CHECK_ID}".keep entry \'{s}\' is ignored: it needs a full 40-character SHA and a reason.'
                  for s in keep if s not in good]


def _compare(root, sha, head):
    """Finding for one pin against main's commit `head`, or None when the pin is up to date."""
    if sha == head:
        return None
    data = root.forge().for_repo(TOOLKIT_REPO).compare(sha, head, counts_only=True)
    status, behind = data["status"], data["ahead_by"]  # `ahead_by`: commits main has and the pin lacks
    if status == "identical":
        return None
    if status == "ahead":
        return f"{behind} commit(s) behind main"
    if status in ("behind", "diverged"):
        return f"not on main ({status}, {behind} commit(s) of main missing)"
    raise ValueError(f"unknown compare status {status!r}")


def check(root):
    """One Result, or None when no workflow pins Botværk by SHA."""
    try:
        pins = find_pins(root)
        if not pins:
            return None
        kept, findings = _kept(root.config)
        notes = [f"{sha[:12]} kept on purpose: {kept[sha]}" for sha in pins if sha in kept]
        todo = [sha for sha in pins if sha not in kept]
        head, skipped, stale = None, todo[MAX_PINS:], False
        if todo:
            start = time.monotonic()
            head = root.forge().for_repo(TOOLKIT_REPO).get_commit("main")["sha"]
            if not re.fullmatch(r"[0-9a-f]{40}", str(head)):
                raise ValueError("main has no commit SHA in the API answer")
        for i, sha in enumerate(todo[:MAX_PINS]):
            if time.monotonic() - start > MAX_SECONDS:
                skipped = todo[i:]
                break
            where = f"{sha} in {', '.join(p.removeprefix('.github/workflows/') for p in pins[sha])}"
            try:
                behind = _compare(root, sha, head)
            except Exception as e:  # one unreadable pin must not hide the others
                findings.append(f"ERROR: could not compare {where} with main, so its age is unknown: {type(e).__name__}: {e}")
                continue
            if behind:
                findings.append(f"{where} is {behind}")
                stale = True
            else:
                notes.append(f"{sha[:12]} is up to date with main")
        if skipped:
            findings.append(f"ERROR: {len(skipped)} of {len(todo)} pins were not compared (limit {MAX_PINS} pins, {MAX_SECONDS} s), "
                            f"so their age is unknown: {', '.join(skipped)}")
        if stale:  # said once, not per pin
            findings.append(f'Newest on main is {head}. Move each stale pin, or keep it under params."{CHECK_ID}".keep '
                            "in .botvaerk/config.json.")
        return Result(CHECK_ID, Status.WARN if findings else Status.PASS, tuple(findings), "; ".join(notes) or f"{len(pins)} pin(s)")
    except Exception as e:  # never block and never pass silently
        return Result(CHECK_ID, Status.WARN, (f"ERROR: the age of the Botværk pins is unknown: {type(e).__name__}: {e}",), "")
