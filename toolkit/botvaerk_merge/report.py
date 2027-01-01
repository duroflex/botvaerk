"""The human signal of the merge bot: ONE open issue per red head ("base is red: <head sha short>", label `merge-red`).

The watch opens it (or comments on it) when `base` is red and the bot cannot or failed to revert it, and the freeze does
when a head has been checked or frozen for too long. The bot never closes it; a person does when `base` is green again.
While the issue is open the run that reported exits 0: the issue is the signal. The issue also remembers that a revert
write failed for a head (a hidden marker), which lifts the freeze for the repairing PR (see watch.freeze).
"""
import hashlib

from . import compat
from . import pr_rules as bot

LABEL = "merge-red"


def title(head):
    return f"base is red: {head[:7]}"


def failed_marker(head):
    return f"<!-- merge-revert-failed: {head} -->"


def by_bot(item):
    """Written by the bot itself (github-actions[bot], type Bot). Anyone else's text is never trusted."""
    user = item.get("user") or {}
    return user.get("login") == bot.BOT_LOGIN and user.get("type") == "Bot"


def find(forge, head):
    """The open issue (never a PR) of this head: label `merge-red`, opened by the bot, with the exact title. Else None."""
    for label in sorted(compat.labels(LABEL)):
        for issue in forge.list_issues("open", label):
            labels = [(x.get("name") if isinstance(x, dict) else x) for x in issue.get("labels") or []]
            if (compat.current(issue.get("title")) == title(head) and label in labels and by_bot(issue)
                    and "pull_request" not in issue):
                return issue
    return None


def bot_texts(forge, issue):
    """Issue body (bot-authored, see find) and the comments the bot wrote, oldest first. Other authors are dropped."""
    comments = forge.list_comments(issue["number"])
    return [compat.current(issue.get("body"))] + [compat.current(c.get("body")) for c in comments if by_bot(c)]


texts = bot_texts


def digest_marker(text):
    return f"<!-- merge-report: {hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]} -->"


def revert_failed(forge, head):
    """True while the open issue of this head records that the bot's revert write failed."""
    issue = find(forge, head)
    return bool(issue) and any(failed_marker(head) in t for t in texts(forge, issue))


def report(forge, cfg, head, lines, write_failed=False):
    """Open the issue of this head or comment on it (nothing new is written when the latest bot text carries the same hash).
    Returns its number."""
    base = bot.code(cfg["base"])
    text = "\n".join(f"- {line}" for line in lines)
    flag = failed_marker(head) if write_failed else ""
    tail = f"\n\n{flag}" if flag else ""
    mark = digest_marker(text + flag)
    issue = find(forge, head)
    if issue:
        if mark in bot_texts(forge, issue)[-1]:   # the latest bot text already says exactly this: no new comment
            return issue["number"]
        forge.add_comment(issue["number"], f"{text}{tail}\n\n{mark}{bot.FOOTER}")
        return issue["number"]
    body = (f"{base} is red or stuck at {bot.code(head[:7])} and the bot cannot repair it by itself:\n\n{text}\n\n"
            f"The bot closes nothing. Fix {base} by hand (or let a PR with the label {bot.code(cfg['unblock_label'])} "
            f"repair it), then close this issue.{tail}\n\n{mark}{bot.FOOTER}")
    return forge.create_issue(title(head), body, [LABEL]).get("number")
