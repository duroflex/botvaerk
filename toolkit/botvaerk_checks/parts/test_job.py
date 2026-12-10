"""A CI job that runs a level of tests; the workflow must define that job id."""
import re

KIND = "test-job"
FIELDS = ("workflow", "job", "level")


def validate(part, root):
    text = root.read(part["workflow"])
    if text is None:
        return [f"Workflow '{part['workflow']}' does not exist; create it or fix the path."]
    jobs = re.split(r"^jobs:\s*$", text, maxsplit=1, flags=re.M)
    if len(jobs) < 2 or not re.search(rf"^[ \t]+{re.escape(part['job'])}:\s*(#.*)?$", jobs[1], re.M):
        return [f"Workflow '{part['workflow']}' has no job '{part['job']}' (level {part['level']}); add it or fix the manifest."]
    return []
