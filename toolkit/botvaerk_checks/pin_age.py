"""How far the caller's pinned Botværk commits are behind Botværk `main` (#435). Warns only, never FAILs: a new commit
upstream or an API outage must not block a pull request."""
import re

from .api import Result, Status

CHECK_ID = "doctor.pin-age"
TOOLKIT_REPO = "duroflex/botvaerk"
MAX_PINS = 5  # API calls are bounded, so a slow API cannot use up the doctor job's time limit

_SHA = r"([0-9a-f]{40})(?![0-9a-zA-Z_./-])"
_PIN_RES = (
    # uses: duroflex/botvaerk[/path]@<sha>, block or flow style
    re.compile(rf"(?:^[ \t]*-?[ \t]*|[{{,][ \t]*)['\"]?uses['\"]?:[ \t]*['\"]?{TOOLKIT_REPO}(?:/[^\s@'\",}}#]*)?@{_SHA}", re.M),
    re.compile(rf"(?:^[ \t]*|[{{,][ \t]*)['\"]?toolkit_ref['\"]?:[ \t]*['\"]?{_SHA}", re.M),
    # a checkout step of the toolkit: `repository:` followed by `ref:` in the same `with:` block
    re.compile(rf"^[ \t]*repository:[ \t]*['\"]?{TOOLKIT_REPO}['\"]?[ \t]*(?:#.*)?\n"
               rf"(?:[ \t]+[\w-]+:.*\n)*?[ \t]+ref:[ \t]*['\"]?{_SHA}", re.M),
)


def find_pins(root):
    """{sha: sorted workflow paths} for every full SHA of Botværk in the workflows of the proposed tree."""
    data = getattr(root, "data", root)
    pins = {}
    for path in data.list_code(".github/workflows/"):
        if not path.endswith((".yml", ".yaml")):
            continue
        text = "\n".join(l for l in (data.read(path) or "").splitlines() if not l.lstrip().startswith("#"))
        for pattern in _PIN_RES:
            for sha in pattern.findall(text):
                pins.setdefault(sha, set()).add(path)
    return {sha: sorted(paths) for sha, paths in sorted(pins.items())}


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
    data = root.api(f"repos/{TOOLKIT_REPO}/compare/{sha}...{head}?per_page=1")
    status, behind = data["status"], data["ahead_by"]  # `ahead_by`: commits main has and the pin lacks
    if status == "identical":
        return None
    if status == "ahead":
        return f"{behind} commit(s) behind main; newest is {head}"
    if status in ("behind", "diverged"):
        return f"not on main ({status}, {behind} commit(s) of main missing); newest is {head}"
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
        if len(todo) > MAX_PINS:
            findings.append(f"ERROR: {len(todo)} different pins, only {MAX_PINS} were compared; pin one commit.")
        if todo:
            head = root.api(f"repos/{TOOLKIT_REPO}/commits/main")["sha"]
            if not re.fullmatch(r"[0-9a-f]{40}", str(head)):
                raise ValueError("main has no commit SHA in the API answer")
        for sha in todo[:MAX_PINS]:
            where = f"{sha} in {', '.join(pins[sha])}"
            try:
                behind = _compare(root, sha, head)
            except Exception as e:  # one unreadable pin must not hide the others
                findings.append(f"ERROR: could not compare {where} with main, so its age is unknown: {type(e).__name__}: {e}")
                continue
            if behind:
                findings.append(f'{where} is {behind}. Move the pin, or keep it under params."{CHECK_ID}".keep in .botvaerk/config.json.')
            else:
                notes.append(f"{sha[:12]} is up to date with main")
        return Result(CHECK_ID, Status.WARN if findings else Status.PASS, tuple(findings), "; ".join(notes) or f"{len(pins)} pin(s)")
    except Exception as e:  # never block and never pass silently
        return Result(CHECK_ID, Status.WARN, (f"ERROR: the age of the Botværk pins is unknown: {type(e).__name__}: {e}",), "")
