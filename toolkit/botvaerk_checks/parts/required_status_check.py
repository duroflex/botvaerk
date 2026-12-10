"""A status check the default branch requires before merge (read from rulesets / branch protection)."""
from . import Skip

KIND = "required-status-check"
FIELDS = ("name",)
NEEDS_TOKEN = True  # reads the repo API; doctor can run it in a separate step that never executes project code


def validate(part, root):
    names = root.required_status_checks()
    if names is None:
        raise Skip(root.status_checks_note)
    if part["name"] not in names:
        return [f"'{part['name']}' is not a required status check; add it to the branch ruleset (owner action)."]
    return []
