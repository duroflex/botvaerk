"""The calls botvaerk-guard makes to the code host (GitHub): read only, through `gh`, standard library only.

The one host file of the guard (docs/forge-seam.md); install.py and cloud-setup.sh copy it beside content_guard.py,
which treats a missing or broken copy like an unreachable host."""
import json
import subprocess


def gh(path):
    """Parsed answer of `gh api <path>` from github.com; None when it fails in any way."""
    try:
        r = subprocess.run(["gh", "api", "--hostname", "github.com", path], capture_output=True, timeout=30)
        return json.loads(r.stdout) if r.returncode == 0 else None
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        return None


def visibility(repo):
    """'private', 'public' or None (the lookup failed). 'internal' counts as public."""
    data = gh(f"repos/{repo}")
    if not isinstance(data, dict) or not isinstance(data.get("private"), bool):
        return None
    return "private" if data["private"] and data.get("visibility", "private") == "private" else "public"


def titles_page(repo, page):
    """The titles on one page (from 1) of all issues and PRs of `repo`: [] past the last, None when unreadable."""
    data = gh(f"repos/{repo}/issues?state=all&per_page=100&page={page}")
    if not isinstance(data, list) or not all(isinstance(i, dict) and isinstance(i.get("title"), str) for i in data):
        return None
    return [i["title"] for i in data]
