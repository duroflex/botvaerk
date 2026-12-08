# Design system templates

Templates for projects that use the Botværk `design-system` skill. **Copy and adapt them in your project.** They are not a Botværk CI check, and no workflow in this repo runs them (the unit tests pass when run directly).

| File | Purpose |
|---|---|
| `check_raw_values.py` | Raw-value check: fails on raw colours, font sizes, font families and shadows in source styles. Python 3 standard library only. |
| `test_check_raw_values.py` | Unit tests for the check. |
| `tokens.example.json` | A small valid token file in the W3C Design Tokens Community Group format (primitive and semantic layers). |
| `design-system-check.yml.example` | A read-only GitHub Actions workflow that runs the tests and the check. |

## Usage

`check_raw_values.py <dir> [--tokens tokens.json]`

- Scans `.css .scss .html .jsx .tsx .vue .svelte` under `<dir>`.
- Skips the file given with `--tokens`, any file with `tokens` in its name, `node_modules`, `.git`, `dist`, `build`.
- A line containing `raw-ok: <reason>` is skipped. The reason is required, so a reviewer sees why.
- Prints one `::error ...::` line per finding. Exit 0 = clean, 1 = findings, 2 = usage error.

Run the tests from this folder's parent: `python3 -m unittest discover -s docs/design-system`.

## Adopting it

1. Copy the files into your project (for example `design-system/`), rename `tokens.example.json` and replace the example values with your owner-approved palette.
2. Copy the workflow example to `.github/workflows/`, adjust the paths, and keep permissions read-only. Review the action reference and pin it in your repo as your profile requires.
3. Adapt the patterns to your UI stack if needed, and keep the unit tests in step.
