# Forge seam

Botværk talks to the code host (GitHub today) through one small interface, so that moving to another host means writing one adapter and new workflow wrappers, not new logic. Decision: [ADR 0285](adr/0285-forge-seam.md). Not every module has moved yet.

All of it is in `toolkit/botvaerk_forge/`: `base.py` (the `Forge` interface and `ForgeError`), `github.py` (`GitHubForge`, the only adapter, and `HttpApi`, its token client) and `fake.py` (`FakeForge`).

## The calls

`base.py` is the list, with each call's contract. A failed call raises `ForgeError` with an HTTP-style `status` (0: no answer). Pull requests, issues, comments and runs are dicts in the GitHub REST shape.

| About | Calls |
|---|---|
| Pull requests | `get_pr` `list_prs` `pr_files` `merge_pr` `update_pr_branch` `convert_to_draft` `close_pr` |
| Issues, comments, labels | `get_issue` `list_issues` `create_issue` `close_issue` `issue_events` `list_comments` `add_comment` `update_comment` `add_labels` `remove_label` |
| Branches, commits, files | `default_branch` `branch_sha` `list_branches` `create_branch` `move_branch` `delete_branch` `merge_branch` `get_commit` `compare` `reachable_from` `file_text` `get_tree` `create_tree` `create_commit` |
| CI | `check_runs` `commit_check_runs` `list_runs` `get_run` `run_jobs` `cancel_run` `rerun_run` `rerun_failed_jobs` `dispatch_workflow` |
| Releases | `release_by_tag` `release_assets` `asset_bytes` |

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

`build.forge-seam` reads the Python files outside `toolkit/botvaerk_forge/` (tests excluded). It fails a file that imports `gh_rest`, runs the `gh` CLI or contains the GitHub API host.

Files that still do are in `.botvaerk/forge-seam-allowlist.json`, a JSON object of path to reason:

```json
{"scripts/example.py": "Not migrated yet; moves when next touched."}
```

Every entry needs a reason. The list only shrinks: when a file no longer needs its line, the check fails until the line is removed. ADR 0285 records the one exception that was added.

## What a second adapter needs

- Every `Forge` method, returning the same dict shapes and raising `ForgeError`.
- A way to choose it: entry points such as the merge bot construct `GitHubForge` themselves today.
- New workflow files that call the same commands.
- The files on the allowlist moved behind the seam, or replaced for that host.
