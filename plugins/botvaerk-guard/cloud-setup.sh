#!/usr/bin/env bash
# Install the botvaerk-guard push check for every repo on this machine (git's system-wide core.hooksPath), from the
# checkout this script is in. Run as root by a cloud environment setup script; safe to run again (updates the files).
# Docs, limits and the setup lines: docs/branch-policy-setup.md, "Cloud environments".
#
# Exit 0: installed. 3: installed but broken, so pushes from opted-in repos are refused. Other: nothing is in place.
# BOTVAERK_GUARD_DIR (absolute) replaces the install folder; GIT_CONFIG_SYSTEM (git's own) the config file;
# BOTVAERK_GUARD_UPSTREAM the repository whose main the installed commit is compared with.
set -uo pipefail
umask 022

src=$(cd "$(dirname "$0")" && pwd)/hooks
root=${BOTVAERK_GUARD_DIR:-/usr/local/lib/botvaerk-guard}
hooks=$root/hooks # core.hooksPath
guard=$root/guard # not in $hooks: prepush.py runs a pre-push.local beside itself
# every hook git runs from core.hooksPath for a client or a plain remote. Not push-to-checkout: its mere presence
# changes what git does.
others="applypatch-msg pre-applypatch post-applypatch pre-commit pre-merge-commit prepare-commit-msg commit-msg
post-commit pre-rebase post-checkout post-merge pre-receive update proc-receive post-receive post-update
reference-transaction pre-auto-gc post-rewrite sendemail-validate post-index-change p4-changelist
p4-prepare-changelist p4-post-changelist p4-pre-submit"

unprotected() {
  echo "botvaerk-guard: NOT INSTALLED, pushes are NOT checked: $*" >&2
  exit 1
}
blocked() {
  rm -f "$guard/prepush.py"
  echo "botvaerk-guard: BROKEN INSTALL, pushes from opted-in repos are refused: $*" >&2
  exit 3
}
put() { # put <file> <mode>, contents on stdin; atomic
  cat >"$1.new" && chmod "$2" "$1.new" && mv -f "$1.new" "$1"
}

case $root in /*) ;; *) unprotected "BOTVAERK_GUARD_DIR must be an absolute path" ;; esac
command -v git >/dev/null 2>&1 || unprotected "git is not installed"
mkdir -p "$hooks" "$guard" || unprotected "cannot create $root"

# Without the guard files the pre-push hook refuses, so anything that stops this script from here on fails closed.
rm -f "$guard/prepush.py" "$guard/content_guard.py" "$guard/forge_github.py" "$guard/stale"

put "$hooks/pre-push" 755 <<'HOOK' || unprotected "cannot write $hooks/pre-push"
#!/bin/sh
# botvaerk-guard machine pre-push. Written by cloud-setup.sh; do not edit, put your own checks in .git/hooks.
root=$(dirname "$(dirname "$0")")
list=.botvaerk/root-files.json

refuse() {
  echo "Blocked by botvaerk-guard (pre-push): $*" >&2
  exit 1
}

# True when the repo has the list in the working tree or on a remote's default branch, and when that cannot be told.
# At least as wide as prepush.py, so no python is needed to leave other repos alone.
opted_in() {
  if top=$(git rev-parse --show-toplevel 2>/dev/null); then
    [ -e "$top/$list" ] || [ -L "$top/$list" ] && return 0
  fi
  refs=$(git for-each-ref --format='%(refname)' refs/remotes) || return 0
  for ref in $refs; do
    case $ref in
    refs/remotes/*/HEAD | refs/remotes/*/main | refs/remotes/*/master)
      found=$(GIT_NO_REPLACE_OBJECTS=1 git ls-tree --full-tree "$ref" -- "$list") || return 0
      [ -n "$found" ] && return 0
      ;;
    esac
  done
  return 1
}

common=$(git rev-parse --git-common-dir) || refuse "the repository cannot be read."

# the repo's own hook, which core.hooksPath hides from git; a hook of the plugin's install.py is not run again
own=$common/hooks/pre-push
if [ ! -x "$own" ] || [ "$(sed -n '2s/^# botvaerk-guard pre-push.*/plugin/p' "$own")" = plugin ]; then
  own=$own.local
  [ -x "$own" ] || own=
fi
# git lfs cannot put its hook in .git/hooks while core.hooksPath is set
lfs=
[ -z "$own" ] && [ -d "$common/lfs" ] && command -v git-lfs >/dev/null 2>&1 && lfs=yes

run_own() { # stdin: what git sent
  if [ -n "$own" ]; then
    "$own" "$@"
  elif [ -n "$lfs" ]; then
    git lfs pre-push "$@"
  else
    cat >/dev/null
  fi
}

if ! opted_in; then
  run_own "$@"
  exit
fi

# written by cloud-setup.sh when main has another guard than the pinned one; a warning, never a verdict
[ -f "$root/guard/stale" ] && cat "$root/guard/stale" >&2

sent=$(mktemp) || refuse "no temporary file."
trap 'rm -f "$sent"' EXIT
cat >"$sent" || refuse "what is being pushed cannot be read."
[ -f "$root/guard/prepush.py" ] && [ -f "$root/guard/content_guard.py" ] ||
  refuse "the guard is not installed completely; run cloud-setup.sh again."
command -v python3 >/dev/null 2>&1 || refuse "python3 not found."
python3 -E -s -B "$root/guard/prepush.py" "$@" <"$sent" || refuse "the guard did not pass this push (exit $?)."
run_own "$@" <"$sent"
HOOK

: | put "$hooks/.botvaerk-machine" 644 # tells install.py to leave this folder alone

broken=
for name in $others; do
  put "$hooks/$name" 755 <<'HOOK' || broken="$broken $name"
#!/bin/sh
# botvaerk-guard pass-through: core.hooksPath hides .git/hooks, so run the repo's own hook from there.
common=$(git rev-parse --git-common-dir 2>/dev/null) || exit 0
hook=$common/hooks/${0##*/}
[ -x "$hook" ] && ! [ "$hook" -ef "$0" ] && exec "$hook" "$@"
exit 0
HOOK
done
# what an older plugin install.py may have put here
rm -f "$hooks/pre-push.local" "$hooks/pre-push.botvaerk.py" "$hooks/content_guard.py" "$hooks/forge_github.py"

previous=$(git config --system --get core.hooksPath)
[ -z "$previous" ] || [ "$previous" = "$hooks" ] ||
  echo "botvaerk-guard: warning: replacing the system core.hooksPath $previous; its hooks no longer run" >&2
git config --system core.hooksPath "$hooks" || unprotected "git config --system failed"
effective=$(cd / && git config --path --get core.hooksPath)
[ "$effective" = "$hooks" ] || unprotected "another git setting overrides core.hooksPath with '$effective'"

[ -z "$broken" ] || blocked "these hooks could not be written:$broken"
for file in forge_github.py content_guard.py prepush.py; do # prepush.py last: the hook needs them
  put "$guard/$file" 644 <"$src/$file" || blocked "cannot copy $src/$file"
done

# the installed hook must import the guard and refuse a deletion of main in an opted-in repo
command -v python3 >/dev/null 2>&1 || blocked "python3 not found"
(cd "$guard" && python3 -E -s -B -c 'import prepush, content_guard, forge_github') || blocked "the guard does not load"
probe=$(mktemp -d) || blocked "no temporary folder"
trap 'rm -rf "$probe"' EXIT
git init -q "$probe" && mkdir "$probe/.botvaerk" && echo '{"allow": [".botvaerk"]}' >"$probe/.botvaerk/root-files.json" ||
  blocked "the self-test could not be set up"
zero=0000000000000000000000000000000000000000
answer=$(cd "$probe" && unset GIT_DIR GIT_WORK_TREE &&
  echo "(delete) $zero refs/heads/main $zero" | "$hooks/pre-push" probe probe 2>&1) &&
  blocked "the self-test push was not refused"
case $answer in
*"never push to 'main'"*) ;;
*) blocked "the self-test failed: $answer" ;;
esac

echo "botvaerk-guard: installed, core.hooksPath = $hooks"

# The setup lines pin a commit, so say when main has another guard. Nothing from here on changes the exit code.
upstream=${BOTVAERK_GUARD_UPSTREAM:-https://github.com/duroflex/botvaerk}
part=plugins/botvaerk-guard
if installed=$(git -C "$src" rev-parse -q --verify HEAD) &&
  mine=$(git -C "$src" rev-parse -q --verify "HEAD:$part") &&
  git init -q --bare "$probe/main" &&
  GIT_TERMINAL_PROMPT=0 timeout -k 5 30 git -C "$probe/main" fetch -q --depth 1 "$upstream" main &&
  newest=$(git -C "$probe/main" rev-parse -q --verify FETCH_HEAD); then
  if [ "$(git -C "$probe/main" rev-parse -q --verify "FETCH_HEAD:$part")" != "$mine" ]; then
    warning="botvaerk-guard: warning: main's $part ($newest) differs from the installed one ($installed); update pin= in the environment's setup script"
    echo "$warning" >&2
    echo "$warning" | put "$guard/stale" 644 || echo "botvaerk-guard: warning: pushes will not repeat this" >&2
  fi
else
  echo "botvaerk-guard: warning: could not check whether main has a newer guard than the installed one" >&2
fi
exit 0
