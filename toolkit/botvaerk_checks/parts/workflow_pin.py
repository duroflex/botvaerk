"""A caller workflow that pins a reusable workflow by full SHA; all such parts must pin the same SHA."""
import re

KIND = "workflow-pin"
FIELDS = ("path", "uses")


def _pins(part, root):
    text = root.read(part["path"])
    if text is None:
        return None, []
    pattern = rf"^\s*-?\s*uses:\s*['\"]?{re.escape(part['uses'])}@(\S+?)['\"]?\s*(?:#.*)?$"
    return text, re.findall(pattern, text, re.M)


def validate(part, root):
    text, refs = _pins(part, root)
    if text is None:
        return [f"Workflow '{part['path']}' does not exist; create it or remove the part."]
    if not refs:
        return [f"Workflow '{part['path']}' has no 'uses: {part['uses']}@<sha>' line; add it."]
    bad = [r for r in refs if not re.fullmatch(r"[0-9a-f]{40}", r)]
    if bad:
        return [f"Workflow '{part['path']}' pins '{part['uses']}' at '{bad[0]}'; pin the full 40-character commit SHA."]
    return []


def validate_group(parts, root):
    shas = {}
    for p in parts:
        for ref in _pins(p, root)[1]:
            shas.setdefault(ref, []).append(p["path"])
    if len(shas) > 1:
        seen = "; ".join(f"{sha[:12]} in {', '.join(sorted(set(paths)))}" for sha, paths in sorted(shas.items()))
        return [f"Workflow pins disagree ({seen}); pin every caller workflow to the same commit SHA."]
    return []
