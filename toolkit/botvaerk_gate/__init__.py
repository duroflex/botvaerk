"""Botvaerk merge gate: the merge-time rule the check engine does not cover (independent QA on claude/* -> a QA base).
Standard library only.

Modules (each runnable with `PYTHONPATH=toolkit python3 -m botvaerk_gate.<name>`):
  gh_rest        tiny GitHub REST helper (the `gh` CLI), injectable for tests
  merge_gate     independent QA report, and the trusted-config export for the engine's base-allowed check
"""
