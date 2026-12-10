"""A project skill: SKILL.md whose front matter name equals the declared name."""
import re

KIND = "skill"
FIELDS = ("name", "path")


def _front_matter_name(text):
    m = re.match(r"---\r?\n(.*?)\r?\n---", text, re.S)
    n = re.search(r"^name:\s*['\"]?([^'\"\r\n]+?)['\"]?\s*$", m.group(1), re.M) if m else None
    return n.group(1) if n else None


def validate(part, root):
    path, name = part["path"], part["name"]
    if not path.endswith("SKILL.md"):
        return [f"Skill path '{path}' must point to a SKILL.md file."]
    text = root.read(path)
    if text is None:
        return [f"Skill '{name}': '{path}' does not exist; create it or remove the part."]
    found = _front_matter_name(text)
    if found != name:
        return [f"Skill file '{path}' has front matter name '{found}', expected '{name}'; fix the name line."]
    return []
