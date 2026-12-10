"""Botvaerk RC flow: claude/* -> batch/<issue>-<topic> -> rc/<date> -> main. Standard library only.

Modules (each runnable with `PYTHONPATH=toolkit python3 -m botvaerk_rc.<name>`):
  gh_rest        tiny GitHub REST helper (the `gh` CLI), injectable for tests
  gh_dispatch    start required workflows on a PR the bot opened (GITHUB_TOKEN PRs start no pull_request runs)
  cut_rc         create rc/<date> and open batch -> rc PRs for finished batches
  sync_batches   after an rc landed on main: delete merged batches, sync the others
  merge_gate     merge-time rules the check engine does not cover (sub-issues closed, independent QA)
  rc_publish     report, pre-release and rc -> main PR
See toolkit/docs/rc-flow.md.
"""
