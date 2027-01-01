# Forge seam

Botværk talks to the code host (GitHub today) through one small interface, so that moving to another host means writing one adapter and new workflow wrappers, not new logic. Decision: [ADR 0285](adr/0285-forge-seam.md).

There are two plug-in places. Everything but the installed pre-push hook is in `toolkit/botvaerk_forge/`: `base.py` (the `Forge` interface and `ForgeError`), `github.py` (`GitHubForge`, the only adapter, and `HttpApi`, its token client), `client.py` (its client on the `gh` CLI), `app_token.py` (the GitHub App token), `path_api.py` (the path client of the bots in `scripts/`) and `fake.py` (`FakeForge`). The hook is installed without the toolkit, so the guard has one host file of its own, `plugins/botvaerk-guard/hooks/forge_github.py` (`visibility`, `titles_page`; read only). `install.py` and `cloud-setup.sh` copy it beside `content_guard.py`, which treats a missing or broken copy like an unreachable host. The scripts need `toolkit/` beside `scripts/`.

## Open a forge

`botvaerk_forge.open_forge(repo=None, token=None, dry_run=False, name=None)` picks the plug-in: the `name` argument, else the environment variable `BOTVAERK_FORGE`, else `github`. An unknown name raises `ForgeError`. Without `token` the GitHub plug-in uses the `gh` CLI and its sign-in. `--context forge` of the check engine reads through it; `--context github` is the same, fixed to GitHub.

## The calls

`base.py` is the list, with each call's contract. A failed call raises `ForgeError` with an HTTP-style `status` (0: no answer). Pull requests, issues, comments and runs are dicts in the GitHub REST shape.

| About | Calls |
|---|---|
| Pull requests | `get_pr` `list_prs` `pr_files` `merge_pr` `update_pr_branch` `convert_to_draft` `close_pr` |
| Issues, comments, labels | `get_issue` `list_issues` `create_issue` `close_issue` `issue_events` `list_comments` `add_comment` `update_comment` `add_labels` `remove_label` |
| Branches, commits, files | `default_branch` `branch_sha` `list_branches` `create_branch` `move_branch` `delete_branch` `merge_branch` `get_commit` `compare` `reachable_from` `file_text` `get_tree` `create_tree` `create_commit` |
| CI | `check_runs` `commit_check_runs` `list_runs` `get_run` `run_jobs` `cancel_run` `rerun_run` `rerun_failed_jobs` `dispatch_workflow` |
| Releases | `release_by_tag` `release_assets` `asset_bytes` |
| Scripts | `recent_closed_prs` `branch_commits` `commit_statuses` `tag_ref` `tag_object` `create_tag` `create_annotated_tag` `create_prerelease` |
| Reading for the gate, the checks and reports | `for_repo` `issue_timeline` `parent_issue` `pr_commits` `pr_commit_shas` `merge_base` `compare_full` `compare_files` `branch_commit` `blob` `file_content` `required_status_checks` `raw_get` |

`raw_get` takes a path in the host's own API. It is behind `root.api` of project checks, `doctor.pin-age` and `scripts/flow_report.py` (with `lib/flow.py`), which are therefore still tied to GitHub, as are the bots that use `path_api.py`. The tag calls need the `gh` CLI (a forge without a token).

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

`build.forge-seam` reads the Python files outside the two plug-in places (`toolkit/botvaerk_forge/`, and the guard's file, named `GUARD_FILE` in the check; tests excluded). It fails a file that imports `gh_rest`, imports `botvaerk_forge.client`, `.github`, `.app_token` or `.path_api`, runs the `gh` CLI or contains the GitHub API host. The five bots that use `path_api` (`branch_cleanup`, `housekeeping`, `labels_prune`, `monthly_cleanup`, `stage_bot`) are excused that one import until they move to Forge calls. It does not see GitHub paths passed to `raw_get` or `path_api.Api`.

A project, or Botvaerk, may excuse a file in `.botvaerk/forge-seam-allowlist.json`, a JSON object of path to reason:

```json
{"scripts/example.py": "Not migrated yet; moves when next touched."}
```

Every entry needs a reason. The list only shrinks: when a file no longer needs its line, the check fails until the line is removed. Botvaerk's own list is empty.

## What a second adapter needs

- Every `Forge` method, returning the same dict shapes and raising `ForgeError`.
- A factory in `FORGES` (`botvaerk_forge/__init__.py`).
- Its own sign-in: the token variables and the App token are still GitHub's.
- New workflow files that call the same commands.
- Its own guard file, like `forge_github.py`.
- `doctor.pin-age`, project checks that use `root.api`, the flow report and the bots on `path_api.py` moved off GitHub paths.
