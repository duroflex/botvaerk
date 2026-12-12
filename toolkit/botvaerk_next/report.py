"""The human signal of the `next` flow: ONE open issue per red head ("next is red: <head sha short>", label `next-red`).

The watch opens it (or comments on it) when `base` is red and the bot cannot or failed to revert it, and the freeze does
when a head has been checked or frozen for too long. The bot never closes it; a person does when `base` is green again.
While the issue is open the run that reported exits 0: the issue is the signal. The issue also remembers that a revert
write failed for a head (a hidden marker), which lifts the freeze for the repairing PR (see watch.freeze).
"""
import hashlib

import botvaerk_merge_bot as bot

LABEL = "next-red"


def title(head):
    return f"next is red: {head[:7]}"


def failed_marker(head):
    return f"<!-- next-revert-failed: {head} -->"


def by_bot(item):
    """Written by the bot itself (github-actions[bot], type Bot). Anyone else's text is never trusted."""
    user = item.get("user") or {}
    return user.get("login") == bot.BOT_LOGIN and user.get("type") == "Bot"


def find(api, head):
    """The open issue (never a PR) of this head: label `next-red`, opened by the bot, with the exact title. Else None."""
    for issue in api.paged(f"/repos/{api.repo}/issues?state=open&labels={LABEL}"):
        labels = [(x.get("name") if isinstance(x, dict) else x) for x in issue.get("labels") or []]
        if (issue.get("title") == title(head) and LABEL in labels and by_bot(issue)
                and "pull_request" not in issue):
            return issue
    return None


def bot_texts(api, issue):
    """Issue body (bot-authored, see find) and the comments the bot wrote, oldest first. Other authors are dropped."""
    comments = api.paged(f"/repos/{api.repo}/issues/{issue['number']}/comments")
    return [issue.get("body") or ""] + [c.get("body") or "" for c in comments if by_bot(c)]


texts = bot_texts


def digest_marker(text):
    return f"<!-- next-report: {hashlib.sha256(text.encode('utf-8')).hexdigest()[:12]} -->"


def revert_failed(api, head):
    """True while the open issue of this head records that the bot's revert write failed."""
    issue = find(api, head)
    return bool(issue) and any(failed_marker(head) in t for t in texts(api, issue))


def report(api, cfg, head, lines, write_failed=False):
    """Open the issue of this head or comment on it (nothing new is written when the latest bot text carries the same hash).
    Returns its number."""
    base = bot.code(cfg["base"])
    text = "\n".join(f"- {line}" for line in lines)
    flag = failed_marker(head) if write_failed else ""
    tail = f"\n\n{flag}" if flag else ""
    mark = digest_marker(text + flag)
    issue = find(api, head)
    if issue:
        if mark in bot_texts(api, issue)[-1]:   # the latest bot text already says exactly this: no new comment
            return issue["number"]
        api.request("POST", f"/repos/{api.repo}/issues/{issue['number']}/comments",
                    {"body": f"{text}{tail}\n\n{mark}{bot.FOOTER}"})
        return issue["number"]
    body = (f"{base} is red or stuck at {bot.code(head[:7])} and the bot cannot repair it by itself:\n\n{text}\n\n"
            f"The bot closes nothing. Fix {base} by hand (or let a PR with the label {bot.code(cfg['unblock_label'])} "
            f"repair it), then close this issue.{tail}\n\n{mark}{bot.FOOTER}")
    return api.request("POST", f"/repos/{api.repo}/issues",
                       {"title": title(head), "body": body, "labels": [LABEL]}).get("number")
