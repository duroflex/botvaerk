# Move from 0.14.0 to 1.0

Run this from a clone of Botværk at the release commit, on a clean git tree of your project.

```sh
PYTHONPATH=<botvaerk>/toolkit python3 -P -m botvaerk_migrate <project> --to <release commit> --version <release>
PYTHONPATH=<botvaerk>/toolkit python3 -P -m botvaerk_migrate <project> --to <release commit> --version <release> --write
```

The first line is a dry run: it prints a diff and a list, and changes nothing. The second writes the changes.
`<project>` defaults to `.`. `--version` is optional and updates a version comment behind a pin. `--write` refuses a
git tree with uncommitted changes unless you add `--force`. The command reads and writes only files in the project,
follows no link and uses no network.

Exit code 0: nothing to do, or written. 1: changes pending (dry run). 2: error.

## What it does

- Moves the pins of Botværk in `.github/workflows` to the release commit: `uses:`, `toolkit_ref` and the `ref` of a
  toolkit checkout. It edits line by line, so comments, indentation and quotes stay.
- Renames the merge bot's workflow, job, labels, markers, branches and package in workflows, `.botvaerk/config.json`
  and `.botvaerk/labels.json`.
- Renames the same names in your Markdown files, inside inline code spans only.

The names and steps are a table in [`toolkit/renames.json`](../toolkit/renames.json).

## What is left for you

It prints each item with the file, the line and the reason. The main ones:

- A caller of the removed simple merge bot keeps its old pin, and keeps working, until you replace it with
  `examples/merge-bot/merge-bot-caller.yml`.
- Labels on the code host, and required check names in branch rules (the merge bot job is now `merge bot`).
- Your own code that imports moved toolkit modules, and the forge seam allowlist, which now needs reasons.
- Updating the plugins, reinstalling the guard, and your own check for personal data.

`doctor` warns while a project still uses an old name.
