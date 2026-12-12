#!/usr/bin/env bash
# Branch policy check. See the `branching` skill (plugins/botvaerk/skills/branching/SKILL.md).
# Input comes from environment variables only:
#   HEAD_REF            head branch of the pull request
#   PR_BODY             pull request description (may be empty)
#   PREFIX              default "claude/"
#   TYPES               comma list, default "feat,fix,chore,docs,eval,sec"
#   REQUIRE_ISSUE_TYPES comma list, default "feat,fix"
#   SAME_REPO           "true" when the PR head repository is this repository (RC and next flow heads are exempt only then)
# Exit 0 = pass, 1 = fail (with ::error:: lines).
set -u

PREFIX="${PREFIX:-claude/}"
TYPES="${TYPES:-feat,fix,chore,docs,eval,sec}"
REQUIRE_ISSUE_TYPES="${REQUIRE_ISSUE_TYPES-feat,fix}"
HEAD_REF="${HEAD_REF:-}"
PR_BODY="${PR_BODY:-}"
DOC="see the branching skill: https://github.com/duroflex/botvaerk/blob/main/plugins/botvaerk/skills/branching/SKILL.md"

fail() { echo "::error title=branch policy::$1 ($DOC)"; exit 1; }

# Dependabot keeps its own names.
case "$HEAD_REF" in dependabot/*) echo "ok: dependabot branch"; exit 0 ;; esac

# RC and next flow heads (batch -> rc, rc -> main, main -> batch sync, next -> main) are named by the bot, never claude/*. Which base each
# may target is judged by build.base-allowed (allowed_bases), not here.
# Only when the head lives in this repository (SAME_REPO=true): a fork's own main, next or batch/* is still judged.
if [ "${SAME_REPO:-}" = "true" ]; then
  case "$HEAD_REF" in batch/*|rc/*|main|next) echo "ok: RC flow branch"; exit 0 ;; esac
fi

case "$HEAD_REF" in
  "$PREFIX"*) ;;
  *) fail "Branch '$HEAD_REF' must start with '$PREFIX' (or be a dependabot branch). Expected ${PREFIX}<type>-<issue>-<topic> or ${PREFIX}<type>-<topic>" ;;
esac

rest="${HEAD_REF#"$PREFIX"}"
type="${rest%%-*}"
if [ "$type" = "$rest" ]; then
  fail "Branch '$HEAD_REF' has no topic. Expected ${PREFIX}<type>-<issue>-<topic> or ${PREFIX}<type>-<topic>"
fi
after="${rest#*-}"

in_list() { case ",$2," in *",$1,"*) return 0 ;; *) return 1 ;; esac; }

in_list "$type" "$TYPES" || fail "Type '$type' is not allowed. Allowed types: $TYPES"

issue=""
topic="$after"
if [[ "$after" =~ ^([0-9]+)-(.+)$ ]]; then
  issue="${BASH_REMATCH[1]}"
  topic="${BASH_REMATCH[2]}"
fi

[[ "$topic" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ ]] || fail "Topic '$topic' must be lowercase letters, digits and single dashes (a-z, 0-9, -)"

if [ -z "$issue" ] && in_list "$type" "$REQUIRE_ISSUE_TYPES"; then
  fail "Type '$type' needs an issue number: ${PREFIX}${type}-<issue>-<topic>, e.g. ${PREFIX}${type}-57-${topic}"
fi

# Issue numbers the body closes: Closes|Fixes|Resolves #N (any case, also close/fix/resolve and -d/-es/-ed).
lower="$(printf '%s' "$PR_BODY" | tr '[:upper:]' '[:lower:]')"
closed="$(printf '%s' "$lower" | grep -oE '(close[sd]?|fix(es|ed)?|resolve[sd]?):? +#[0-9]+' | grep -oE '[0-9]+$' | sort -u)"

if [ -n "$issue" ]; then
  printf '%s\n' "$closed" | grep -qx "$issue" || fail "Branch names issue #$issue, so the PR description must contain 'Closes #$issue'"
  other="$(printf '%s\n' "$closed" | grep -vx "$issue" | grep -v '^$' | head -1)"
  [ -z "$other" ] || fail "PR closes #$other but the branch names #$issue. One PR closes one issue: fix the branch or the description"
else
  m="$(printf '%s\n' "$closed" | grep -v '^$' | head -1)"
  [ -z "$m" ] || fail "PR closes #$m but the branch names no issue. Rename the branch to ${PREFIX}${type}-${m}-${topic}"
fi

echo "ok: $HEAD_REF"
