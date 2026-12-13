"""Render the facts as a short Markdown report in plain words. PR titles and labels are untrusted text: they are cleaned, never evaluated."""
import re
import statistics

from .collect import TYPE_RE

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


def problems(f, cfg):
    """Plain sentences: what is wrong or unproven about one PR."""
    out, qa = [], f["qa"]
    if not f["merged"]:
        out.append("is not merged (closed or reopened)")
    if f["kind"] not in cfg["qa_exempt_kinds"]:
        if qa["state"] == "missing":
            out.append("has no QA report")
        elif qa["state"] == "fail":
            out.append("QA said FAIL")
        elif qa["same_model"]:
            out.append(f"QA used the same model as the builder ({clean(qa['model'])}), so it is not independent")
        elif not qa["builder_model"]:
            out.append("does not say which model built it, so QA independence is unknown")
        if qa["stale"] and qa["state"] != "missing":
            out.append("QA looked at an older version of the code")
    for label in cfg["required_checks"]:
        state = f["checks"].get(label, "missing")
        if state != "pass":
            out.append({"fail": f"check \"{label}\" failed", "running": f"check \"{label}\" is still running"}
                       .get(state, f"check \"{label}\" did not run"))
    out += [f"used a waiver ({clean(w)})" for w in f["waivers"]]
    if f["reverted"]:
        out.append("was reverted")
    return out


def attention(facts, cfg):
    lines = [f"- {link(f)} {plain_title(f)}: {'; '.join(p)}." for f in facts if (p := problems(f, cfg))]
    return ["## Needs your attention", ""] + (lines or [NOTHING])


def changelog(facts, cfg):
    users = [f for f in facts if f["kind"] in ("feature", "fix")]
    groups = {}
    for f in sorted(users, key=lambda f: f["kind"] != "feature"):   # features first, then fixes
        groups.setdefault(clean(f["outcome"]) if f["outcome"] else None, []).append(f)
    out = ["## What changes for users", ""]
    for outcome, items in sorted(groups.items(), key=lambda kv: kv[0] is None):
        out += [f"**{outcome or 'Other changes'}**", ""]
        out += [f"- {'Fix: ' if f['kind'] == 'fix' else ''}{plain_title(f)} ({link(f)})" for f in items] + [""]
    if not users:
        out += ["No change for users.", ""]
    rest = [f for f in facts if f["kind"] not in ("feature", "fix")]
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
    if qa["state"] == "fail":
        return "❌ FAIL" + who
    return "⚠️ PASS, same model" + who if qa["same_model"] else "✅ PASS" + who


def evidence(facts, cfg):
    labels = list(cfg["checks"])
    shown = [f for f in facts if f["kind"] != "sync" or problems(f, cfg)]
    out = ["## Quality evidence", "", "| PR | QA | " + " | ".join(labels) + " |", "|---|---|" + "---|" * len(labels)]
    for f in shown:
        cells = []
        for label in labels:
            cell = mark(f["checks"].get(label), label in cfg["required_checks"])
            if label == "mutation" and f["mutation"] is not None:
                cell += f" {f['mutation']}%"
            cells.append(cell)
        out.append(f"| {link(f)} {plain_title(f)} | {qa_cell(f, cfg)} | " + " | ".join(cells) + " |")
    if len(shown) < len(facts):
        out += ["", f"Not listed: {len(facts) - len(shown)} sync PRs with all required checks green."]
    return out


def effort(facts, cfg):
    kinds = {k: sum(f["kind"] == k for f in facts) for k in ("feature", "fix", "chore", "sync")}
    times = [(f["cycle_minutes"], f) for f in facts if f["cycle_minutes"] is not None]
    out = ["## Effort", "", f"- {len(facts)} PRs: {kinds['feature']} features, {kinds['fix']} fixes, "
           f"{kinds['chore']} chores, {kinds['sync']} syncs."]
    if times:
        longest = max(times, key=lambda t: t[0])
        out.append(f"- Time from opened to merged: median {duration(statistics.median(t[0] for t in times))}, "
                   f"longest {duration(longest[0])} ({link(longest[1])}).")
    return out + [f"- Reverted: {sum(f['reverted'] for f in facts)}."]


def watch(facts, cfg):
    out = []
    for f in facts:
        if f["risky_files"]:
            first = ", ".join(f"`{clean(p)}`" for p in f["risky_files"][:3])
            more = f" and {len(f['risky_files']) - 3} more" if len(f["risky_files"]) > 3 else ""
            out.append(f"- {link(f)} changes sensitive files: {first}{more}. Check this part works after deploy.")
        if f["waivers"]:
            out.append(f"- {link(f)} used a waiver ({'; '.join(clean(w) for w in f['waivers'])}). A risk was accepted, not removed.")
        if f["reverted"]:
            out.append(f"- {link(f)} was reverted. Make sure it is really gone.")
    return ["## After deploy, watch", ""] + (out or ["Nothing special to watch."])


def render(facts, cfg):
    sections = [attention(facts, cfg), changelog(facts, cfg), evidence(facts, cfg), effort(facts, cfg), watch(facts, cfg)]
    return "\n".join("\n".join(s) + "\n" for s in sections)
