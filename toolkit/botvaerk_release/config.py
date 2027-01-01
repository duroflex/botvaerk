"""Config of the release report: the `release_report` object of the caller's .botvaerk/config.json. Every key is optional."""
import json

from botvaerk_merge.compat import OLD_REVERT_LABEL

DEFAULTS = {
    "checks": {"tests": "tests", "mutation": "mutation", "security": "security", "merge gate": "merge-gate"},   # label -> check run name
    "required_checks": ["tests", "security", "merge gate"],   # labels that must be green on the PR head
    "mutation_regex": r"mutation score[: ]+(\d+)%",           # searched in the title and summary of the check runs
    "revert_labels": ["merge:reverted", OLD_REVERT_LABEL],
    "waiver_labels": ["risk:accepted"],
    "waiver_texts": [],                                       # texts in the PR body or comments that count as an explicit acceptance (none by default)
    "accepted_risk_files": [],                                # a PR that adds lines to one of these files counts as accepting a risk
    "sync_head_branches": ["main"],                           # a PR whose head branch is one of these, from this same repo, is a sync
    "risky_paths": ["deploy/", ".github/", "security/"],      # path prefixes to watch after deploy
    "feature_types": ["feat", "feature"],                     # prefixes (or claude/<type>- branches) that are features; an unknown prefix is "Other changes"
    "security_types": ["sec", "security"],                    # listed for users as "Security fixes"
    "chore_types": ["chore", "docs", "ci", "test", "build", "style", "refactor"],
    "qa_exempt_kinds": ["sync"],                              # kinds that need no QA report
    "sync_exempt_checks": ["merge-gate"],                     # checks (name or label) a sync need not pass: they judge QA, which syncs skip
    "qa_trusted_associations": ["OWNER", "MEMBER", "COLLABORATOR"],   # author_association values whose QA comments count
    "ignore_skipped_runs": True,                              # a skipped run does not replace an older real result (docs-only PRs)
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
