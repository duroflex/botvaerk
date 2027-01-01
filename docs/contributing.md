# Contributing

Contributions are by invitation only. Botværk is under the [Apache 2.0 licence](../LICENSE), so you may use, copy and change it in your own repository.

You may open an [issue](https://github.com/duroflex/botvaerk/issues) to report a problem or share an idea, but there is no promise of an answer. For a security problem, please do not post details in public; say only that you have one.

The rest of this page is for invited contributors, and for anyone who changes their own copy.

## Send a change

1. Branch from a fresh `main`: `claude/<type>-<issue>-<topic>` (types `feat,fix,chore,docs,eval,sec`; `feat` and `fix` need the issue number). The `branching` skill has the full rules.
2. One coherent change is one PR. The description says `Closes #N` and has a "How it was verified" section with real pasted output.
3. Add one changelog fragment `changelog.d/<issue>-<topic>.md` (see `changelog.d/README.md`). `docs` branches need none. Never edit `CHANGELOG.md` or bump a `version` in a feature PR, because parallel PRs would conflict. The version release PR (`claude/chore-<issue>-release-<version with dashes>`) assembles the fragments.
4. Keep skills short and generic. Project facts belong in a project's profile, not here.

## Rules for the plugin folder

`plugins/botvaerk` must stay free of hooks, scripts, build files and command code blocks, so that it can be listed in plugin directories. Enforcement code goes in `plugins/botvaerk-guard`, setup commands go in `docs/`, and templates for infrastructure go in `examples/`. CI checks this with `scripts/check_plugin_dir.py`.

## Run the tests

From the repository root. Python 3, standard library only.

```bash
python3 -m unittest discover -s toolkit/tests -t toolkit   # check engine, bots and release flows
python3 -m unittest discover -s scripts                    # repository scripts
(cd plugins/botvaerk-guard/hooks && python3 -m unittest)   # git guard
```

## Add a check

One file, one rule, one owner role, with PASS, FAIL and SKIP tests. The contract is under "Add a check" in `toolkit/README.md`.

## What a version number promises

From 1.0.0, a change that breaks what projects rely on means a new first number. What they rely on is `toolkit/surface.json`, written by `python3 scripts/public_surface.py --write`: the reusable workflows (inputs, secrets, outputs, job names, permissions), check ids with their events and param names, config and guard keys, labels, commands with their options, skills, and the files in `examples/`, extras included. A pull request that removes or changes an entry needs a changelog fragment with a bullet that starts with `**Breaking**` (the words elsewhere, or in a comment, do not count). Scripts in `scripts/` count when `docs/`, `examples/`, a skill or a reusable workflow names them (not decision records or the notes for who works on Botværk).

The script does not see environment settings (such as `STAGE_BOT_OWNERS`), keys nested inside a param (such as `allowed_bases[].bases`), the keys of `manifest.json` and `rules.json`, param defaults, or a param a check reads in an unusual way. Nor does it cover the Python modules inside the toolkit, message texts, or what the files in `examples/` hold beyond the workflows they call. A change there that breaks a project still needs the **Breaking** bullet.
