"""The names of before the rename (#535). Read only: the bot writes the new names. Remove this module in 2.0."""
import re

# the reusable workflow a caller pinned before the rename still uses
OLD_REUSABLE = "reusable-next-bot.yml"
OLD_REUSABLE_PATH = ".github/workflows/" + OLD_REUSABLE

# labels on open pull requests and issues
OLD_REVERT_LABEL = "next:reverted"
OLD_UNBLOCK_LABEL = "next:unblock"
OLD_RED_LABEL = "next-red"
OLD_LABELS = {"merge:reverted": OLD_REVERT_LABEL, "merge:unblock": OLD_UNBLOCK_LABEL, "merge-red": OLD_RED_LABEL}

# marker branches (queue-waiting, release-waiting) and scratch branches
BRANCH_PREFIX, OLD_BRANCH_PREFIX = "merge-bot/", "next-bot/"


def labels(name):
    """The labels that mean `name`: itself and, for a default name, the one the old version put on."""
    return {name, OLD_LABELS.get(name, name)}


def branches(name):
    """A branch of the bot and the name the old version gave it, the new one first."""
    return [name, OLD_BRANCH_PREFIX + name.removeprefix(BRANCH_PREFIX)]


def current(text):
    """A comment, issue title or commit message of the old version, written the way it is written now."""
    text = re.sub(r"(?m)^Next-group: ", "Merge-group: ", text or "")
    text = text.replace("<!-- next-revert-failed: ", "<!-- merge-revert-failed: ").replace("<!-- next-report: ", "<!-- merge-report: ")
    return re.sub(r"^next is red: ", "base is red: ", text)
