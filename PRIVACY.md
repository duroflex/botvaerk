# Privacy

Botværk (the `botvaerk` and `botvaerk-guard` plugins) collects no data. It has no server, no telemetry and no network calls of its own.

- `botvaerk` is instructions (skills) and templates that Claude Code reads on your machine.
- `botvaerk-guard` runs a local hook that reads the git command Claude is about to run and your `.botvaerk/config.json`; in repos with `.botvaerk/root-files.json` it also writes a git `pre-push` hook into the repo's hooks directory. Nothing leaves your machine.

What Claude does with your project is governed by your Claude Code and Anthropic terms, not by this plugin.

Questions: open an issue at https://github.com/duroflex/botvaerk/issues.
