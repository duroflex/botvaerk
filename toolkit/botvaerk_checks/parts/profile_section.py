"""A section of .botvaerk/profile.md that must exist and be filled."""
KIND = "profile-section"
FIELDS = ("title",)


def validate(part, root):
    body = root.profile.section(part["title"])
    if body is None:
        return [f"Profile section '{part['title']}' is missing from .botvaerk/profile.md; add the heading."]
    if not body.strip():
        return [f"Profile section '{part['title']}' is empty; fill it in."]
    return []
