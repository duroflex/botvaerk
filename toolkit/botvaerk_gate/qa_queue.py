"""QA queue labels of a pull request (`.github/workflows/merge-qa-queue.yml`): `python3 -m botvaerk_gate.qa_queue`.

`qa:needed` + `qa:tier-light|qa:tier-deep` while an independent QA report is missing, `qa:done` once validate.qa-report passes.
Drafts and low-risk or trivial diffs get no qa:* label; closed and fork PRs are left alone. The engine runs with the rules of
`--trusted-root` (the base commit). An engine that cannot be run or read changes no label and exits 1.
Environment: PR_NUMBER, the CI job's repository, and the forge's sign-in.
"""
import argparse
import json
import os
import re
import subprocess
import sys

from botvaerk_forge import ForgeError, ci, open_forge

CHECKS = "validate.qa-tier,validate.qa-report"
COLORS = {"qa:done": "0E8A16", "qa:needed": "FBCA04"}
DESCRIPTION = "QA queue (set by the qa queue workflow)"


def _run(argv):
    p = subprocess.run(argv, stdout=subprocess.PIPE, text=True, check=False)
    return p.returncode, p.stdout


def wanted(results, draft):
    """The qa:* labels the PR should carry, or None when the engine gave no QA tier (labels stay as they are)."""
    by_id = {r["check_id"]: r for r in results}
    found = re.search(r"tier=([a-z]+)", by_id.get("validate.qa-tier", {}).get("evidence") or "")
    tier = found.group(1) if found else ""
    if tier not in ("light", "deep", "trivial", "low"):
        return None
    if draft or tier in ("trivial", "low"):
        return []
    if by_id.get("validate.qa-report", {}).get("status") == "PASS" and by_id["validate.qa-tier"].get("status") != "FAIL":
        return ["qa:done"]
    return ["qa:needed", f"qa:tier-{tier}"]


def main(argv=None, forge=None, runner=_run):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pr", type=int, default=os.environ.get("PR_NUMBER") or None)
    ap.add_argument("--trusted-root", required=True)
    a = ap.parse_args(argv)
    if not a.pr:
        ap.error("--pr is required")
    repo = ci.repo()
    try:
        forge = forge or open_forge(repo)
        pr = forge.get_pr(a.pr)
        if pr["state"] != "open" or (pr["head"].get("repo") or {}).get("full_name") != repo:
            print("closed or fork PR: nothing to do")
            return 0
        rc, out = runner([sys.executable, "-m", "botvaerk_checks", "run", "--event", "pr", "--only", CHECKS, "--context",
                          "github", "--repo", repo, "--pr", str(a.pr), "--trusted-root", a.trusted_root, "--format", "json"])
        if rc not in (0, 1):   # 1: a check failed, which is normal here
            ci.error(f"engine failed with exit code {rc}")
            return 1
        want = wanted(json.loads(out), pr.get("draft"))
        if want is None:
            print("no QA tier from the engine (check missing or skipped): no labels set")
            return 0
        have = [label["name"] for label in pr.get("labels") or () if label["name"].startswith("qa:")]
        for label in have:
            if label not in want:
                forge.remove_label(a.pr, label)
        for label in want:
            forge.create_label(label, COLORS.get(label, "5319E7"), DESCRIPTION)
            if label not in have:
                forge.add_labels(a.pr, [label])
    except (ForgeError, KeyError, TypeError, ValueError) as e:
        ci.error(f"QA queue failed: {e}")
        return 1
    print(f"labels now: {' '.join(want) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
