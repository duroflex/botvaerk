"""A CODEOWNERS entry: the pattern is owned by the named owner.

Why: workflow files come from the PR head (design 3a), so the owner must be code owner of
`.github/workflows/` and `.botvaerk/`. GitHub enforces this only when code-owner review is required
in branch protection, which doctor cannot make true; doctor checks the file, you turn the rule on.
"""
KIND = "codeowners"
FIELDS = ("path", "pattern", "owner")


def validate(part, root):
    path, pattern, owner = part["path"], part["pattern"], part["owner"]
    text = root.read(path)
    if text is None:
        return [f"CODEOWNERS file '{path}' is missing; create it with a line '{pattern} {owner}'."]
    seen = False
    for line in text.splitlines():
        tokens = line.split("#", 1)[0].split()
        if not tokens or tokens[0] != pattern:
            continue
        seen = True
        if owner in tokens[1:]:
            return []
    if seen:
        return [f"In '{path}' the pattern '{pattern}' is not owned by '{owner}'; add '{owner}' to that line."]
    return [f"'{path}' has no line for pattern '{pattern}'; add '{pattern} {owner}'."]
