"""Entry point: `PYTHONPATH=toolkit python3 -m botvaerk_next queue|watch|sync [--dry-run]`.

Environment: GITHUB_TOKEN, optional SYNC_TOKEN (only the sync's merges call), GITHUB_REPOSITORY and the INPUT_* variables of `.github/workflows/next-bot.yml`
(see `common.load_cfg`). `--dry-run` sends no write (the API client refuses any non-GET call).
"""
import argparse
import os
import sys

from botvaerk_forge import GitHubForge, HttpApi

from . import sync_main, tested_merge, watch
from .common import load_cfg

SYNC_ACTIONS = ("queue", "watch", "sync")
ACTIONS = {"queue": tested_merge.main, "watch": watch.main, "sync": sync_main.main}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("action", choices=sorted(ACTIONS))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("GITHUB_TOKEN and GITHUB_REPOSITORY are required", file=sys.stderr)
        return 2
    try:
        cfg = load_cfg()
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    sync_token = os.environ.get("SYNC_TOKEN", "").strip()   # optional; used only for the merges call of the sync, never printed
    if sync_token and a.action in SYNC_ACTIONS:
        cfg["sync_forge"] = GitHubForge(api=HttpApi(sync_token, repo, a.dry_run))
    return ACTIONS[a.action](GitHubForge(api=HttpApi(token, repo, a.dry_run)), cfg, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
