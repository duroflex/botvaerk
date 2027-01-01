"""`python3 -m botvaerk_checks pr-info`: the one "read and validate the PR" step of the workflows.

A run started by hand or by a bot has no pull request event, so the PR is read through the forge. It must be open and its head
must be the commit the run reports on. Outputs `base`, `head`, `head_ref`, `base_ref`, `labels`, written only when all is well.
With `--skip-main` nothing is validated: it outputs `skip=true` when the head is this repository's own `main`, which branch
policy does not judge. Any doubt exits 1. Values come through the environment: PR, RUN_SHA and the CI job's repository.
"""
import argparse
import os
import re

from botvaerk_forge import ForgeError, ci, open_forge

PR_RE = re.compile(r"[0-9]{1,9}")


def _outputs(pr):
    return {"base": pr["base"]["sha"], "head": pr["head"]["sha"], "head_ref": pr["head"]["ref"], "base_ref": pr["base"]["ref"],
            "labels": ",".join(label["name"] for label in pr.get("labels") or ())}


def main(argv=None, forge=None):
    ap = argparse.ArgumentParser(prog="botvaerk_checks pr-info", description=__doc__.split("\n")[0])
    ap.add_argument("--pr", default=os.environ.get("PR", ""))
    ap.add_argument("--run-sha", default=os.environ.get("RUN_SHA", ""))
    ap.add_argument("--skip-main", action="store_true")
    a = ap.parse_args(argv)
    if not PR_RE.fullmatch(a.pr):
        ci.error("input pr must be digits only")
        return 1
    try:
        forge = forge or open_forge(ci.repo())
        pr = forge.get_pr(int(a.pr))
        if a.skip_main:
            if pr["head"]["ref"] == "main" and (pr["head"].get("repo") or {}).get("full_name") == forge.repo:
                print("head main: not judged here")
                ci.set_output("skip", "true")
            return 0
        if pr["state"] != "open":
            ci.error(f"PR #{a.pr} is not open ({pr['state']})")
            return 1
        values = _outputs(pr)
    except (ForgeError, KeyError, TypeError) as e:
        ci.error(f"cannot read PR #{a.pr}: {e}")
        return 1
    if values["head"] != a.run_sha:
        ci.error(f"stale run: PR #{a.pr} head is {values['head']} but this run is on {a.run_sha}")
        return 1
    for name, value in values.items():
        ci.set_output(name, value)
    return 0
