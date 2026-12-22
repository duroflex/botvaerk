"""A `run:` step in a changed workflow or composite action must not lose a failure in a pipe (#404).

GitHub's default shell is `bash -e` without pipefail, so `check.sh | tee log` is green when check.sh fails. A step is fine with
`shell: bash` (GitHub adds `-o pipefail`), with `set -o pipefail` before the pipe, or when nothing can be lost (see lib/pipes.py).
"""
from ..api import Result, Status
from ..lib import pipes, rules
from .build_actions_pinned import is_workflow


def _default_shell(node):
    for key in ("defaults", "run"):
        node = node.get(key) if isinstance(node, dict) else None
    return node.get("shell") if isinstance(node, dict) else None


def _pipefail(shell):
    """False: a POSIX shell without pipefail. True: with it. None: another language, or unknown, so not judged."""
    if shell is None:
        return False
    if not isinstance(shell, str):
        return None
    words = shell.split()
    if not words or words[0].rsplit("/", 1)[-1] not in ("bash", "sh"):
        return None
    return words == ["bash"] or "pipefail" in words


def problems(path, text):
    """One sentence per step that loses a failure. Raises WorkflowError when the file cannot be read."""
    doc = rules.load_workflow(text.lstrip("\ufeff"))
    if not isinstance(doc, dict):
        return []
    runs, jobs = doc.get("runs"), doc.get("jobs")
    if path.startswith(".github/actions/"):
        jobs = {"runs": runs} if isinstance(runs, dict) else {}
    out = []
    for job_id, job in jobs.items() if isinstance(jobs, dict) else []:
        if not isinstance(job, dict) or not isinstance(job.get("steps"), list):
            continue
        inherited = _default_shell(job) or _default_shell(doc)
        windows = "windows" in str(job.get("runs-on", "")).lower()  # its default shell is pwsh
        for number, step in enumerate(job["steps"], 1):
            if not isinstance(step, dict) or not isinstance(step.get("run"), str):
                continue
            shell = step.get("shell") or inherited
            state = _pipefail(shell)
            if state is None or (shell is None and windows):
                continue
            found = pipes.lost_failures(step["run"], state)
            if found:
                where = f"step '{step['name']}'" if step.get("name") else f"step {number}"
                out.append(f"{path} job {job_id}, {where}: {', '.join(found)} hides a failure of the first command; "
                           "add `set -o pipefail` before it or `shell: bash` to the step")
    return out


class Pipefail:
    id = "build.pipefail"
    stage = "build"
    owner = "sre"
    events = frozenset({"pr", "local"})
    requires = frozenset({"changed_files"})

    def run(self, ctx):
        changes = getattr(ctx, "pr_file_changes", None) or []
        removed = {c["filename"] for c in changes if c.get("status") == "removed"}
        files = [p for p in ctx.changed_files if is_workflow(p) and p not in removed]
        errs, unread, judged = [], [], 0
        for path in files:
            text = ctx.read(path)
            if text is None:
                continue  # deleted (local runs list deletions too); build.actions-pinned fails an unreadable file
            try:
                errs += problems(path, text)
                judged += 1
            except (rules.WorkflowError, RecursionError) as e:
                unread.append(f"{path} is not judged ({e}); write it as plain block-style YAML")
        if not judged and not unread:
            return Result(self.id, Status.SKIP, ("no workflow files changed",))
        status = Status.FAIL if errs else Status.WARN if unread else Status.PASS
        return Result(self.id, status, tuple(errs + unread), f"{judged} workflow files")


CHECKS = [Pipefail()]
