"""Lean Kanban helpers: flow metrics, Project column mover, event-driven alerts. Standard library only.

The functions are pure (lists in, values out). Only `metrics.fetch_events` talks to GitHub, through REST.
"""
