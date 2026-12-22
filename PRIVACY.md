# Privacy

Botværk (the `botvaerk` and `botvaerk-guard` plugins) collects no data. It has no server, no telemetry. Its only network calls are the ones `botvaerk-guard` makes with your own git and `gh` (below).

- `botvaerk` is instructions (skills) and templates that Claude Code reads on your machine.
- `botvaerk-guard` runs a local hook that reads the git command Claude is about to run and your `.botvaerk/config.json`; in repos with `.botvaerk/root-files.json` it also writes a git `pre-push` hook into the repo's hooks directory. Before a push from such a repo the hook reads what would be published and, with your own `gh` login, asks GitHub for the visibility of the target and of repos cloned nearby and for the issue and PR titles of the private ones. They are held in memory and compared locally; nothing is sent anywhere else.

What Claude does with your project is governed by your Claude Code and Anthropic terms, not by this plugin.

Questions: open an issue at https://github.com/duroflex/botvaerk/issues.
