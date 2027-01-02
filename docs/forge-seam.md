# Forge seam

Botværk talks to the code host (GitHub today) through one small interface, so that moving to another host means writing one adapter and new workflow wrappers, not new logic. Decision: [ADR 0285](adr/0285-forge-seam.md).

There are two plug-in places. Everything but the installed pre-push hook is in `toolkit/botvaerk_forge/`: `base.py` (the `Forge` interface and `ForgeError`), `github.py` (`GitHubForge`, the only adapter, and `HttpApi`, its token client), `ci.py` (what a CI job tells a script), `client.py` (its client on the `gh` CLI), `app_token.py` (the GitHub App token) and `fake.py` (`FakeForge`). The hook is installed without the toolkit, so the guard has one host file of its own, `plugins/botvaerk-guard/hooks/forge_github.py` (`visibility`, `titles_page`; read only). `install.py` and `cloud-setup.sh` copy it beside `content_guard.py`, which treats a missing or broken copy like an unreachable host. The scripts need `toolkit/` beside `scripts/`.

## Open a forge

`botvaerk_forge.forge_name(name, configured)` picks the plug-in: the `name` argument, else the environment variable `BOTVAERK_FORGE`, else `configured` (the key `forge` of the trusted `.botvaerk/config.json`), else `github`. `open_forge(repo=None, token=None, dry_run=False, name=None, configured=None)` uses that name. An unknown name raises `ForgeError`. Only the check engine reads the config key; scripts and bots go by `BOTVAERK_FORGE`. Without `token` the GitHub plug-in uses the `gh` CLI and its sign-in. `--context forge` of the check engine reads through it; `--context github` is the same, fixed to GitHub.

## The calls

`base.py` is the list, with each call's contract. A failed call raises `ForgeError` with an HTTP-style `status` (0: no answer). Pull requests, issues, comments and runs are dicts in the GitHub REST shape.

| About | Calls |
|---|---|
| Pull requests | `get_pr` `list_prs` `pr_files` `merge_pr` `update_pr_branch` `convert_to_draft` `close_pr` |
| Issues, comments, labels | `get_issue` `list_issues` `create_issue` `close_issue` `issue_events` `list_comments` `add_comment` `update_comment` `add_labels` `remove_label` |
| Branches, commits, files | `default_branch` `branch_sha` `list_branches` `create_branch` `move_branch` `delete_branch` `merge_branch` `get_commit` `compare` `reachable_from` `file_text` `get_tree` `create_tree` `create_commit` |
| CI | `check_runs` `commit_check_runs` `list_runs` `get_run` `run_jobs` `cancel_run` `rerun_run` `rerun_failed_jobs` `dispatch_workflow` |
| Releases | `release_by_tag` `release_assets` `asset_bytes` |
| Scripts and reports | `get_branch` `branch_names` `list_artifacts` `delete_artifact` `delete_run` `delete_run_logs` `list_labels` `create_label` `delete_label` `reopen_issue` `commit_prs` `pr_body_edited_at` `recent_closed_prs` `branch_commits` `commit_statuses` `tag_ref` `tag_object` `create_tag` `create_annotated_tag` `create_prerelease` |
| Reading for the gate, the checks and reports | `for_repo` `issue_timeline` `parent_issue` `pr_commits` `pr_commit_shas` `merge_base` `compare_full` `compare_files` `branch_commit` `blob` `file_content` `required_status_checks` `pr_url` `repo_comments` `queued_runs` `raw_get` |

`raw_get` takes a path in the host's own API. It is behind `root.api(path)` of project checks, which is therefore **GitHub only**: a check that uses it is tied to GitHub. Botvaerk's check engine and scripts use named calls. The tag calls need the `gh` CLI (a forge without a token). The scripts open the forge with `preview=True`, so a dry run prints each write and sends nothing.

## The CI job

`botvaerk_forge.ci` is the one place that knows how a CI job talks to a script: `repo()`, `token()`, `event_name()`, `event_path()`, `event()`, `ref_name()`, `run_id()`, `workflow_ref()`, `commit_bot()`, `write_summary(text)`, `set_output(name, value)`, `error(text)`, `warning(text)`, `group(title)` and `end_group()`. `var(what)` gives a variable's name, for messages that ask for it. A log command stays on one line: `%` and line breaks are escaped. An output of several lines goes between two random marks.

## Thin workflows

A workflow checks out code, hands over values through `env` and calls a command. `scripts/check_thin_workflows.py` fails a `run:` block with more than 12 lines that are no comment, one that runs `gh` or names the API host, and a step that uses `actions/github-script`, unless `.botvaerk/thin-workflows-allowlist.json` gives a reason for that step. Stale lines fail too. A step that runs before trusted code is checked out cannot call the repo's Python; keep it short.

Commands for what workflows did in shell: `python3 -m botvaerk_checks pr-info` (read and validate a PR), `python3 -m botvaerk_gate.qa_queue` (QA labels) and `python3 -m botvaerk_gate.merge_gate --qa-bases-from-config`, and for the Hotfix jobs `botvaerk_release/hotfix_ci.py` (run by file path with `-I`).

## Checks for one host

A check that judges GitHub's own files or features has the class attribute `forge = "github"`. On a project with another forge the engine skips it: "only for projects on github". The name comes from `forge_name`, with the config read from the trusted base only, so a PR cannot change it for itself. A wrong name stops the run.

## Add a call

Add one only when a module needs it.

1. `base.py`: the method, with a docstring if the name does not say it all.
2. `github.py`: implement it through `self._call`, which turns client errors into `ForgeError`.
3. `fake.py`: the same method in memory; record a write in `writes`.
4. `toolkit/tests/test_forge.py`: test the adapter with a fake API object.

## Test with the fake

Pass the module a `FakeForge` seeded with what it should see, then look at `writes`. No network.

```python
forge = FakeForge(prs={7: {"number": 7, "state": "open"}})
forge.add_comment(7, "hello")   # normally done by the code under test
assert forge.writes == [("add_comment", 7, "hello")]
```

## The check and the allowlist

`build.forge-seam` reads the Python files outside the two plug-in places (`toolkit/botvaerk_forge/`, and the guard's file, named `GUARD_FILE` in the check; tests excluded). It fails a file that imports `gh_rest`, imports or names as an attribute `botvaerk_forge.client`, `.github` or `.app_token`, loads one of them by file path, has a string that looks like a GitHub REST path (`repos/...`, `orgs/...`, `{repo}/issues`), runs the `gh` CLI or contains the GitHub API host. It reads strings as written, so a path built from pieces, or one relative to the repository, is not seen.

A project, or Botvaerk, may excuse a file in `.botvaerk/forge-seam-allowlist.json`, a JSON object of path to reason:

```json
{"scripts/example.py": "Not migrated yet; moves when next touched."}
```

Every entry needs a reason. The list only shrinks: when a file no longer needs its line, the check fails until the line is removed. Botvaerk's own list is empty.

## Names of the host in core code

With `params: {"build.forge-seam": {"core_words": true}}` (off unless a project asks; Botvaerk's config asks) the check also fails a core file that names GitHub in code: a string or an identifier that holds `GITHUB_`, `github.com` (also written `github\.com` in a pattern), `api.github`, or a log command `::error`, `::warning`, `::notice`, `::add-mask`, `::group`, `::debug` or `::set-output` (bytes strings count too).

Core files are the Python files the rule above reads, except a file whose classes with an `id` all say `forge = "github"`. Not judged: comments, docstrings, the arguments `help=`, `description=` and `epilog=`, and links to Botvaerk's own pages (`https://github.com/duroflex/botvaerk/` followed by `blob`, `tree`, `issues` or `pull`).

Excused files are listed, like the others, in `.botvaerk/forge-words-allowlist.json`. It is a separate file, so a line in it never excuses a direct call to the host. Botvaerk's own list holds two scripts that projects copy and run without the toolkit (`docs/a11y/`, `docs/design-system/`), the guard's installed hook and `lib/rules.py` (GitHub links and workflow wiring for `any.rules-alive`).

## What a second plug-in needs

- Every `Forge` method, returning the same dict shapes and raising `ForgeError`, and a factory in `FORGES` (`botvaerk_forge/__init__.py`).
- A class in `HOSTS` (`botvaerk_forge/ci.py`): its variable names, its log commands and the CI bot's commit identity. Summary and outputs are files today; override them if the host differs.
- Its own sign-in: the App token is still GitHub's.
- New workflow files that call the same commands.
- Its own guard file, like `forge_github.py`.
- Its own checks for its workflow files, in place of the skipped GitHub ones.
- Project checks that use `root.api`, and the `lib/rules.py` wiring, moved to calls of their own.
