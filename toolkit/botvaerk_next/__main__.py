"""Entry point: `PYTHONPATH=toolkit python3 -m botvaerk_next queue|watch|sync [--dry-run]`.

Environment: GITHUB_TOKEN, optional SYNC_TOKEN (only the sync's merges call), optional PUSH_APP_ID + PUSH_APP_PRIVATE_KEY (an App
token is minted in-process for the writes to the base branch only), GITHUB_REPOSITORY and the INPUT_* variables of `.github/workflows/reusable-next-bot.yml`
(see `common.load_cfg`). `--dry-run` sends no write (the API client refuses any non-GET call).
"""
import argparse
import os
import sys

from botvaerk_forge import GitHubForge, HttpApi

from . import mint_app_token, sync_main, tested_merge, watch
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
    push_env, app_id, app_key = (os.environ.get(k, "").strip() for k in ("INPUT_PUSH_ENVIRONMENT", "PUSH_APP_ID", "PUSH_APP_PRIVATE_KEY"))
    if (app_id or app_key) and not push_env:   # mint only inside an environment: a repository secret is readable by any branch's workflow
        print("error: push_app_id / push_app_private_key were passed but push_environment is empty: the App key must live in an "
              "environment (deployment branch policy: the default branch only), not in a repository secret; set push_environment", file=sys.stderr)
        return 2
    if push_env:
        if not (app_id and app_key):   # opted in but the secrets did not arrive: never fall back to the weaker token silently
            print("error: push_environment is set but push_app_id / push_app_private_key are empty: the caller must pass both "
                  "secrets by name (`push_app_id: ${{ secrets.NAME }}`), the environment of the job supplies the values", file=sys.stderr)
            return 2
        if not a.dry_run:
            push_token = mint_app_token.main()
            if not isinstance(push_token, str):
                return 2   # fail closed, nothing is pushed with GITHUB_TOKEN instead
            cfg["push_forge"] = GitHubForge(api=HttpApi(push_token, repo))
    return ACTIONS[a.action](GitHubForge(api=HttpApi(token, repo, a.dry_run)), cfg, a.dry_run)


if __name__ == "__main__":
    sys.exit(main())
