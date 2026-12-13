"""Config of the release report: the `release_report` object of the caller's .botvaerk/config.json. Every key is optional."""
import json

DEFAULTS = {
    "checks": {"tests": "tests", "mutation": "mutation", "security": "security", "merge gate": "merge-gate"},   # label -> check run name
    "required_checks": ["tests", "security", "merge gate"],   # labels that must be green on the PR head
    "mutation_regex": r"mutation score[: ]+(\d+)%",           # searched in the title and summary of the check runs
    "revert_labels": ["next:reverted"],
    "waiver_labels": ["risk:accepted"],
    "waiver_texts": [],                                       # texts in the PR body or comments that count as an explicit acceptance (none by default)
    "accepted_risk_files": [],                                # a PR that adds lines to one of these files counts as accepting a risk
    "sync_head_branches": ["main"],                           # a PR whose head branch is one of these is a sync from it
    "risky_paths": ["deploy/", ".github/", "security/"],      # path prefixes to watch after deploy
    "chore_types": ["chore", "docs", "ci", "test", "build", "style", "refactor"],
    "sync_title_regex": r"^(?:\w+(?:\([^)]*\))?:\s*)?(sync|merge)\b",                   # bot sync PRs: no QA needed, folded into one count
    "qa_exempt_kinds": ["sync"],
}


def load_config(path=None):
    """Defaults, overlaid with `release_report` from a config file (a JSON file with that key). ValueError on a wrong shape."""
    cfg = json.loads(json.dumps(DEFAULTS))
    if not path:
        return cfg
    with open(path, encoding="utf-8") as f:
        user = json.load(f).get("release_report", {})
    if not isinstance(user, dict):
        raise ValueError("release_report must be an object")
    for key, value in user.items():
        if key not in DEFAULTS:
            raise ValueError(f"release_report: unknown key {key!r}")
        if type(value) is not type(DEFAULTS[key]):
            raise ValueError(f"release_report.{key} must be a {type(DEFAULTS[key]).__name__}")
        cfg[key] = value
    return cfg
