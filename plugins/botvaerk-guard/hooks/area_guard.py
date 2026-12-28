"""Keep Write/Edit inside the area claimed in the target file's worktree (`areas claim`, see the toolkit README).

Refused: a file owned by another CODEOWNERS area that is not shared. Nothing happens without a claim or a CODEOWNERS
file, or outside a git repo. Paths are matched by the toolkit's own `areas` code, so there is one matcher; a claim is
made with the toolkit, so it is normally there. CODEOWNERS is read from the working tree; `build.area-claim` and
`build.pr-area` judge the change again with the trusted base.
"""
import os
import subprocess
import sys

CLAIM_FILE = "botvaerk-area"  # in the git dir of the worktree, written by `areas claim`


def refusal(target, toolkit):
    """Why writing `target` breaks the claim of its worktree, or None."""
    target = os.path.realpath(target)
    where = os.path.dirname(target)
    while not os.path.isdir(where) and where != os.path.dirname(where):
        where = os.path.dirname(where)  # the write may create the folders
    try:
        r = subprocess.run(["git", "-C", where, "rev-parse", "--absolute-git-dir"], capture_output=True, text=True,
                           timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0 or not os.path.isfile(os.path.join(r.stdout.strip(), CLAIM_FILE)):
        return None
    try:
        if not toolkit:
            raise ImportError
        sys.path.insert(0, toolkit)
        from botvaerk_checks import areas
        try:
            claim = areas.read_claim(where)
            found = areas.AreaMap(where)  # ValueError: no CODEOWNERS file
            path = found.relative(target)
        except (OSError, ValueError):
            return None
        area, shared = found.area(path), found.shared
    except Exception:  # whatever goes wrong in the toolkit, the hook warns and allows
        print("botvaerk-guard: warning: an area is claimed, but no toolkit with a working `areas` was found "
              "(toolkit_path / BOTVAERK_TOOLKIT); the write is not checked.", file=sys.stderr)
        return None
    if not claim or not area or area == claim or area in shared:
        return None
    return (f"{path} is owned by area '{area}', but this worktree has claimed '{claim}'. Hand this part to the agent "
            f"that owns '{area}' (its own worktree and PR), or re-claim with "
            "`python3 -m botvaerk_checks areas claim <area>`.")
