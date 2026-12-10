"""Start the required checks of a PR that the bot opened itself. Standard library only.

PRs and pushes made with the Actions GITHUB_TOKEN start no `pull_request` runs (GitHub rule), so the bot dispatches the
required workflows on the PR's head branch (`workflow_dispatch` events DO start). Shared by `cut_rc` (batch -> rc) and
`sync_batches` (main -> batch). The merge bot counts these runs only when its caller sets `accept_dispatch_runs: true`.

Which workflow files to dispatch is a parameter (`workflows`, file names under .github/workflows). A workflow that
judges a PR (the merge gate) has no pull_request event on dispatch and reads the PR by number: list it in `pr_input`;
it gets the input `pr` and must name the PR in its display title (`run-name: ... #<N>`), so two PRs sharing one head
SHA are not mixed up.

Needs `actions: write` (dispatch, read runs) and `issues: write` (PR comment) on the token. The dispatched file is the
one on the head ref, so a workflow file that does not exist (or lacks `workflow_dispatch`) on that branch fails and is
reported, never skipped silently.
"""
import re

from .gh_rest import ApiError

DISPATCHED, SKIPPED, WOULD, FAILED = "dispatched", "skipped (run exists)", "would dispatch", "FAILED"
COUNTED_EVENTS = ("pull_request", "workflow_dispatch")
WORKFLOW_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.ya?ml")   # fullmatch: a bare file name, never a path


def parse_workflows(text):
    """Space, comma or newline separated workflow file names -> list. ValueError on anything that is not a bare file name."""
    names = [w for w in re.split(r"[\s,]+", text or "") if w]
    for w in names:
        if not WORKFLOW_RE.fullmatch(w):
            raise ValueError(f"'{w}' is not a workflow file name like checks.yml")
    return names


def parse_dispatch_lists(check_text, pr_input_text):
    """(workflows, pr_input). ValueError when pr_input names a workflow that is not in the dispatched list: it would
    never be dispatched with its `pr` input, so the check would silently not run for that PR."""
    workflows, pr_input = parse_workflows(check_text), parse_workflows(pr_input_text)
    extra = [w for w in pr_input if w not in workflows]
    if extra:
        raise ValueError(f"pr_input_workflows {extra} must also be listed in check_workflows")
    return workflows, pr_input


def has_run(api, workflow, sha, ref, pr=None):
    """True if `workflow` already has a run for this head, so a rerun does not dispatch twice.

    Only runs on this head SHA and branch with event pull_request or workflow_dispatch count (not schedule, push,
    other branches). Any conclusion counts: a failed run is a real verdict, and re-running failed jobs is done in the
    Actions UI, not by this script. `pr` is set for a workflow whose verdict is per PR: the run must name this PR in
    its display title (`#<N>`)."""
    data = api.get(f"repos/{{repo}}/actions/workflows/{workflow}/runs?head_sha={sha}&branch={ref}&per_page=100")
    for r in data.get("workflow_runs") or []:
        if r.get("event") not in COUNTED_EVENTS:
            continue
        if r.get("head_sha", sha) != sha or r.get("head_branch", ref) != ref:
            continue
        if pr is not None and not re.search(rf"#{int(pr)}(?!\w)", r.get("display_title") or ""):
            continue
        return True
    return False


def dispatch_checks(api, number, workflows, pr_input=(), dry_run=False):
    """Dispatch `workflows` for PR `number` on its head branch. Returns (ref, sha, [(workflow, result)]).

    Raises ApiError only if the PR itself cannot be read. A failed dispatch or run lookup is a FAILED result."""
    pr = api.get(f"repos/{{repo}}/pulls/{number}")
    ref, sha = pr["head"]["ref"], pr["head"]["sha"]
    results = []
    for wf in workflows:
        try:
            if has_run(api, wf, sha, ref, number if wf in pr_input else None):
                results.append((wf, SKIPPED))
            elif dry_run:
                results.append((wf, WOULD))
            else:
                body = {"ref": ref}
                if wf in pr_input:
                    body["inputs"] = {"pr": str(number)}
                api.request("POST", f"repos/{{repo}}/actions/workflows/{wf}/dispatches", body)
                results.append((wf, DISPATCHED))
        except ApiError as e:
            results.append((wf, f"{FAILED} ({e})"))
    return ref, sha, results


def failed(results):
    return [wf for wf, r in results if r.startswith(FAILED)]


def short(results):
    return ", ".join(f"{wf} {r}" for wf, r in results) or "none configured"


def comment_body(ref, sha, results):
    lines = [f"Checks dispatched by the bot on `{ref}` (head `{sha[:7]}`), because PRs opened with the Actions "
             "token start no `pull_request` runs:", ""]
    lines += [f"- `{wf}`: {r}" for wf, r in results]
    if failed(results):
        lines += ["", "**Not all checks started. The merge bot waits for them.** Fix the cause (a workflow file or "
                  "its `workflow_dispatch` trigger missing on this branch? merge `main` into it) and rerun the script."]
    return "\n".join(lines) + "\n"


def run(api, number, workflows, pr_input=(), dry_run=False):
    """Dispatch and, when something happened, comment on the PR. Returns (results, text for a report row)."""
    ref, sha, results = dispatch_checks(api, number, workflows, pr_input, dry_run)
    text = short(results)
    if not dry_run and any(r != SKIPPED for _, r in results):   # none or all skipped = nothing new to say
        try:
            api.request("POST", f"repos/{{repo}}/issues/{number}/comments", {"body": comment_body(ref, sha, results)})
        except ApiError as e:
            text += f"; comment not posted ({e})"
    return results, text
