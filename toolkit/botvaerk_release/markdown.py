"""Render the facts as a short Markdown report in plain words. PR titles and labels are untrusted text: they are cleaned, never evaluated."""
import re
import statistics

from .collect import TYPE_RE

USER_KINDS = ("feature", "fix", "security", "other")   # kinds listed under "What changes for users"
NOTHING = "Nothing needs your attention: every change has a passing independent QA and green checks."


def clean(text):
    """One line, no HTML, no table breaks, no @mentions."""
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text.replace("<", "&lt;").replace(">", "&gt;").replace("|", "\\|").replace("@", "@​")


def link(f):
    return f"[#{f['number']}]({f['url']})" if f["url"] else f"#{f['number']}"


def plain_title(f):
    title = re.sub(r"\s*\(#\d+\)\s*$", "", TYPE_RE.sub("", f["title"], count=1))
    return clean(title[:1].upper() + title[1:])


def duration(minutes):
    if minutes is None:
        return "unknown"
    m = round(minutes)
    if m < 60:
        return f"{m} min"
    if m < 24 * 60:
        return f"{m // 60} h {m % 60} min"
    return f"{m // (24 * 60)} d {m % (24 * 60) // 60} h"


def undone(facts):
    """{N: revert PR number} for PRs in this release that a merged revert PR in it undoes. Pairing is strict: the revert's title is
    `Revert "<title of N>"`, or its body says "Reverts #N" / "This reverts #N" / "This reverts commit <N's merge commit>", or the title or body of a PR that says "revert" names the first 7 or more hex characters of N's merge commit.
    The `merge:reverted` label is not needed."""
    out = {}
    for f in facts:
        if not (f.get("is_revert") or f.get("says_reverts")) or not f["merged"]:
            continue
        for g in facts:
            if g["number"] == f["number"]:
                continue
            sha = (g.get("merge_sha") or "").lower()
            if (g["number"] in f.get("reverts_prs", ()) or (f.get("reverts_title") and f["reverts_title"] == re.sub(r"\s*\(#\d+\)\s*$", "", g["title"].strip()))
                    or (sha and any(sha.startswith(x) for x in f.get("reverts_shas", ())))):
                out.setdefault(g["number"], f["number"])
    return out


def gone_numbers(facts):
    """PRs that are undone, and the revert PRs that undid them: out of the feature list and the counts, listed once under Effort."""
    pairs = undone(facts)
    return set(pairs) | set(pairs.values())


def required_checks(f, cfg):
    """Labels of the checks this PR must pass. A sync skips the ones in `sync_exempt_checks` (by label or check name)."""
    if f["kind"] != "sync":
        return list(cfg["required_checks"])
    return [x for x in cfg["required_checks"] if x not in cfg["sync_exempt_checks"] and cfg["checks"].get(x) not in cfg["sync_exempt_checks"]]


def qa_issues(qa):
    """Plain sentences about a QA report that exists but cannot be fully trusted."""
    out = []
    if qa["state"] == "fail":
        out.append("QA said FAIL")
    if qa["no_qa_by"]:
        out.append("QA report doesn't say who checked")
    elif qa["same_model"]:
        out.append(f"QA was done by the same model that built it ({clean(qa['model'])})")
    elif qa["unknown_independence"]:
        out.append("can't tell if QA was independent (the model of the builder or of QA is not clear)")
    if qa["stale"]:
        out.append("QA looked at an older version of the code")
    if qa["older_than_change"]:
        out.append("QA was done before the last change")
    return out


def problems(f, cfg, gone=()):
    """Plain sentences: what is wrong or unproven about one PR. Syncs have nothing of their own to prove, but their checks still count."""
    out, qa = [], f["qa"]
    if not f["merged"]:
        out.append("is not merged (closed or reopened)")
    if f["kind"] not in cfg["qa_exempt_kinds"]:
        if qa["state"] == "missing":
            out.append("has no QA report from a trusted reviewer" if qa["untrusted_only"] else "has no QA report")
        elif qa["state"] == "noverdict":
            out.append("QA report has no verdict")
            out += qa_issues(qa)
        else:
            out += qa_issues(qa)
    for label in required_checks(f, cfg):
        state = f["checks"].get(label, "missing")
        if state != "pass":
            out.append({"fail": f"check \"{label}\" failed", "running": f"check \"{label}\" is still running"}
                       .get(state, f"check \"{label}\" did not run"))
    if f["kind"] == "sync":
        return out
    if f.get("is_revert") and f["merged"] and f["number"] not in set(gone.values() if isinstance(gone, dict) else ()):
        out.append("is a revert that doesn't say what it undoes")
    out += [f"used a waiver ({clean(w)})" for w in f["waivers"]]
    if f["reverted"] and f["number"] not in gone:
        out.append("was reverted")
    return out


def headline(facts, cfg):
    gone = gone_numbers(facts)
    users = sum(f["kind"] in USER_KINDS and f["number"] not in gone for f in facts)
    need = [f for f in facts if f["kind"] not in cfg["qa_exempt_kinds"]]
    passed = sum(f["qa"]["state"] == "pass" and not qa_issues(f["qa"]) for f in need)
    red = sum(any(f["checks"].get(c) != "pass" for c in required_checks(f, cfg)) for f in facts)
    return (f"**{len(facts)} changes · {users} for users · QA: {passed}/{len(need)} passed · "
            f"checks: {'all green' if not red else f'{red} not green'}**")


def attention(facts, cfg):
    gone = undone(facts)
    lines = [f"- {link(f)} {plain_title(f)}: {'; '.join(p)}." for f in facts if (p := problems(f, cfg, gone))]
    return ["## Needs your attention", ""] + (lines or [NOTHING])


def changelog(facts, cfg):
    gone = gone_numbers(facts)
    users = [f for f in facts if f["kind"] in USER_KINDS and f["number"] not in gone]
    groups = {}
    for f in sorted(users, key=lambda f: f["kind"] != "feature"):   # features first, then fixes
        # outcome groups first, then "Security fixes", then "Other changes" (unknown types, and changes with no outcome)
        key = (1, "Security fixes") if f["kind"] == "security" else (2, "Other changes") if f["kind"] == "other" or not f["outcome"] else (0, clean(f["outcome"]))
        groups.setdefault(key, []).append(f)
    out = ["## What changes for users", ""]
    for (_, name), items in sorted(groups.items(), key=lambda kv: kv[0][0]):
        out += [f"**{name}**", ""]
        out += [f"- {'Fix: ' if f['kind'] == 'fix' else ''}{plain_title(f)} ({link(f)})" for f in items] + [""]
    if not users:
        out += ["No change for users.", ""]
    rest = [f for f in facts if f["kind"] not in USER_KINDS and f["number"] not in gone]
    if rest:
        out += [f"Behind the scenes: {len(rest)} small changes (chores, docs, CI, syncs). Users see nothing.", "",
                "<details><summary>List</summary>", ""]
        out += [f"- {plain_title(f)} ({link(f)})" for f in rest] + ["", "</details>"]
    return out


def mark(state, required):
    return {"pass": "✅", "fail": "❌", "running": "⚠️ running"}.get(state, "⚠️ not run" if required else "–")


def qa_cell(f, cfg):
    qa = f["qa"]
    if qa["state"] == "missing":
        return "–" if f["kind"] in cfg["qa_exempt_kinds"] else "⚠️ missing"
    who = f" ({clean(qa['model'])})" if qa["model"] else ""
    unsure = " ⚠️ version not stated" if qa["no_reviewed_head"] else ""   # old reports: freshness is only guessed from dates
    if qa["state"] == "noverdict":
        return "⚠️ no verdict" + who + unsure
    if qa["state"] == "fail":
        return "❌ FAIL" + who + unsure
    return ("⚠️ PASS, see above" if qa_issues(qa) else "✅ PASS") + who + unsure


def evidence(facts, cfg):
    labels = list(cfg["checks"])
    shown = [f for f in facts if f["kind"] != "sync"]
    out = ["## Quality evidence", "", "| PR | QA | " + " | ".join(labels) + " |", "|---|---|" + "---|" * len(labels)]
    for f in shown:
        cells = []
        for label in labels:
            cell = mark(f["checks"].get(label), label in cfg["required_checks"])
            if label == "mutation" and f["mutation"] is not None:
                cell += f" {f['mutation']}%"
            cells.append(cell)
        out.append(f"| {link(f)} {plain_title(f)} | {qa_cell(f, cfg)} | " + " | ".join(cells) + " |")
    return out + ["", "_In plain words: **merge gate** is the bot's rules check, including that QA was done by someone other than the builder. "
                  "**Mutation** shows how well the tests catch bugs that were injected on purpose. "
                  "A **waiver** is a risk someone accepted on purpose._"]


def effort(facts, cfg):
    pairs, gone = undone(facts), gone_numbers(facts)
    kinds = {k: sum(f["kind"] == k and f["number"] not in gone for f in facts) for k in ("feature", "fix", "security", "other", "chore", "sync")}
    extra = "".join(f", {kinds[k]} {name}" for k, name in (("security", "security fixes"), ("other", "other")) if kinds[k])
    times = [(f["cycle_minutes"], f) for f in facts if f["cycle_minutes"] is not None]
    out = ["## Effort", "", f"- {len(facts)} PRs: {kinds['feature']} features, {kinds['fix']} fixes, "
           f"{kinds['chore']} chores, {kinds['sync']} syncs{extra}" + (f", {len(gone)} tried and undone (below)." if gone else ".")]
    if times:
        longest = max(times, key=lambda t: t[0])
        out.append(f"- Time from opened to merged: median {duration(statistics.median(t[0] for t in times))}, "
                   f"longest {duration(longest[0])} ({link(longest[1])}).")
    syncs = kinds["sync"]
    if syncs:
        out.append(f"- {syncs} sync{'s' if syncs != 1 else ''} from main (kept out of the table above; their checks are still counted).")
    by_number = {f["number"]: f for f in facts}
    out += [f"- PR {link(by_number[n])} was tried and undone in this release (reverted by {link(by_number[r])})." for n, r in sorted(pairs.items())]
    return out + [f"- Reverted: {sum(f['reverted'] for f in facts)}."]


def watch(facts, cfg):
    out, gone = [], undone(facts)
    for f in facts:
        if f["kind"] == "sync":   # main's changes, already shipped; red checks are in Attention
            continue
        if f["risky_files"]:
            names = "<br>".join(f"`{clean(p)}`" for p in f["risky_files"])
            out.append(f"- {link(f)} changes sensitive files "
                       f"({len(f['risky_files'])}): check it still works after deploy. "
                       f"<details><summary>Files</summary>{names}</details>")
        if f["waivers"]:
            out.append(f"- {link(f)} used a waiver ({'; '.join(clean(w) for w in f['waivers'])}). A risk was accepted, not removed.")
        if f["reverted"] and f["number"] not in gone:
            out.append(f"- {link(f)} was reverted. Make sure it is really gone.")
    return ["## After deploy, watch", ""] + (out or ["Nothing special to watch."])


def render(facts, cfg):
    sections = [[headline(facts, cfg)], attention(facts, cfg), changelog(facts, cfg), evidence(facts, cfg), effort(facts, cfg), watch(facts, cfg)]
    return "\n".join("\n".join(s) + "\n" for s in sections)
