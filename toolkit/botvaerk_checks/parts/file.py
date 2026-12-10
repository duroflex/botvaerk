"""A file or folder that must exist."""
KIND = "file"
FIELDS = ("path",)


def validate(part, root):
    if root.exists(part["path"]):
        return []
    return [f"File '{part['path']}' is declared in the manifest but missing; create it or remove the part."]
