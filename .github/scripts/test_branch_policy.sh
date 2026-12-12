#!/usr/bin/env bash
# Tests for branch_policy.sh. Run: bash .github/scripts/test_branch_policy.sh
cd "$(dirname "$0")" || exit 1
pass=0; bad=0
t() { # expected(0|1) head_ref body [env assignments...]
  local want="$1" ref="$2" body="$3"; shift 3
  env "$@" HEAD_REF="$ref" PR_BODY="$body" bash ./branch_policy.sh >/dev/null 2>&1
  local got=$?
  if [ "$got" = "$want" ]; then pass=$((pass+1)); else bad=$((bad+1)); echo "FAIL (want $want got $got): $ref | $body | $*"; fi
}
t 0 "dependabot/npm_and_yarn/x-1.2.3" ""
t 0 "claude/feat-57-split-parser" "Closes #57"
t 0 "claude/feat-57-split-parser" "fixes #57 and more"
t 0 "claude/fix-3-a" "RESOLVES #3"
t 0 "claude/chore-bump-deps" ""
t 0 "claude/docs-12-readme" "Closes #12"
t 0 "claude/sec-tighten-perms" "no issue"
t 1 "claude/feat-split-parser" "Closes #57"
t 1 "claude/fix-typo" ""
t 1 "claude/feat-57-split-parser" ""
t 1 "claude/feat-57-split-parser" "Closes #58"
t 1 "claude/feat-57-split-parser" "Closes #57, closes #58"
t 1 "claude/chore-x" "Closes #9"
t 1 "claude/wip-1-x" "Closes #1"
t 1 "claude/feat-1-Bad_Topic" "Closes #1"
t 1 "claude/feat-1-a--b" "Closes #1"
t 1 "claude/feat" ""
t 1 "feature/x" ""
t 0 "main" "" SAME_REPO=true
t 0 "batch/118-rc-flow" "" SAME_REPO=true
t 0 "rc/2026-12-10" "" SAME_REPO=true
t 0 "next" "" SAME_REPO=true
t 1 "next" "" SAME_REPO=false
t 1 "next" ""
t 1 "main" "" SAME_REPO=false
t 1 "main" ""
t 1 "batch/118-rc-flow" "" SAME_REPO=false
t 1 "rc/2026-12-10" ""
t 1 "mainline" ""
t 1 "batchy/x" ""
t 1 "release" ""
t 1 "claude/feat-7-x" "Mentions #7 only"
t 0 "bot/feat-a" "" PREFIX=bot/ TYPES=feat REQUIRE_ISSUE_TYPES=
t 1 "bot/feat-a" "" PREFIX=bot/ TYPES=feat REQUIRE_ISSUE_TYPES=feat
t 1 "bot/fix-1-a" "Closes #1" PREFIX=bot/ TYPES=feat
# The workflow carries an inline copy of branch_policy.sh; it must match exactly.
inline=$(python3 -c 'import yaml,sys;w=yaml.safe_load(open("../workflows/branch-policy.yml"));print(w["jobs"]["branch-policy"]["steps"][-1]["run"],end="")')
if [ "$inline" = "$(cat ./branch_policy.sh)" ]; then pass=$((pass+1)); else bad=$((bad+1)); echo "FAIL: workflow inline copy differs from branch_policy.sh"; fi
# The dispatch path (#225): the job name is unchanged, the PR is read through the REST API (digits only) and feeds the same env.
python3 - <<'PY' || bad=$((bad+1))
import yaml,sys
w=yaml.safe_load(open("../workflows/branch-policy.yml"))
on=w.get("on",w.get(True))
job=w["jobs"]["branch-policy"]
steps=job["steps"]
ok=(job["name"]=="branch policy" and "pull_request" in on and "workflow_call" in on
    and on["workflow_dispatch"]["inputs"]["pr"]["type"]=="string"
    and "pull-requests" not in job["permissions"]
    and "gh api" in steps[0]["run"] and "pulls/$PR" in steps[0]["run"] and "[0-9]" in steps[0]["run"]
    and steps[-1]["env"]["HEAD_REF"].startswith("${{ github.head_ref ||")
    and "steps.pr.outputs.body" in steps[-1]["env"]["PR_BODY"]
    and "steps.pr.outputs.same_repo" in steps[-1]["env"]["SAME_REPO"]
    and "${{" not in steps[0]["run"])
if not ok: print("FAIL: branch-policy.yml dispatch path is missing or changed"); sys.exit(1)
PY
echo "passed $pass, failed $bad"
[ "$bad" = 0 ]
