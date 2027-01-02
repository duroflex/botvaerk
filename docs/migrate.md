# Move from 0.14.0 to 1.0

Run this from a clone of Botværk at the release commit, on a clean git tree of your project.

```sh
PYTHONPATH=<botvaerk>/toolkit python3 -P -m botvaerk_migrate <project> --to <release commit> --version <release>
PYTHONPATH=<botvaerk>/toolkit python3 -P -m botvaerk_migrate <project> --to <release commit> --version <release> --write
```

The first line is a dry run: it prints a diff and a list, and changes nothing. The second writes the changes.
`<project>` defaults to `.`. `--version` is optional and updates a version comment behind a pin. The command reads and
writes only files in the project, follows no link and uses no network. `--write` refuses a git tree with uncommitted
changes unless you add `--force`, and replaces all files or none, also on Ctrl-C.
Exit code 0: nothing to do, or written. 1: changes pending (dry run). 2: error.

## What it does

It reads the workflows in `.github/workflows`, the composite actions in `.github/actions`, `.botvaerk/config.json`
and `.botvaerk/labels.json`, and changes values in place, so comments, layout and quotes stay.

- Moves the pins of Botværk to the release commit: `uses:`, `toolkit_ref` and the `ref` of a toolkit checkout. A
  workflow name changes only together with its pin, also a name from before 0.14.0.
- Renames what is Botværk's: the merge bot's workflow in `uses:`, its inputs and job in calls of it, the wake job,
  its labels, and its package in a `python3 -m` call in a job whose checkout moves.
- Renames old names in your Markdown files where an inline code span is exactly the name.
The names and steps are a table in [`toolkit/renames.json`](../toolkit/renames.json).

## What is left for you

It changes nothing it is not sure of, and lists it with the file, the line and the reason: a file it cannot read
safely (anchors, values over several lines), a name that may be your own, a pin in a script. Check the list; it
cannot see everything, such as a pin kept outside the files it reads. The main items:

- A caller of the removed simple merge bot keeps its old pin, and keeps working, until you replace it with
  `examples/merge-bot/merge-bot-caller.yml`.
- Labels on the code host, required check names in branch rules (the merge bot job is now `merge bot`) and rules for
  the bot's branches.
- Your own code that imports moved toolkit modules, and the forge seam allowlist, which now needs reasons.
- Run steps that the new check `build.pipefail` fails, and gates ignored by `build.ci-green`.
- Updating the plugins, reinstalling the guard, your own check for personal data, and the removed label `flow-report`.

Your own workflow names stay as they are. `doctor` warns while a project still uses an old name or a 0.14.0 pin.

## Plugins

Add the marketplace at the `release` branch, so that you get released versions only. If you added it without `#release`, remove it and add it again. Removing it also uninstalls the plugins, so install them again:

```
/plugin marketplace remove botvaerk
/plugin marketplace add duroflex/botvaerk#release
/plugin install botvaerk@botvaerk
/plugin install botvaerk-guard@botvaerk
```
