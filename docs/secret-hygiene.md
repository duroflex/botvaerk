# Secret hygiene defaults

Copy-paste material for the secret-hygiene step of `/botvaerk:setup`. Defensive only: it keeps secrets out of Git and catches slips before they leave your machine. The CI scan (`.github/workflows/security-secret-scan.yml`) stays the backstop; this adds a local check before the commit exists.

If a secret has already been committed: revoke it first, then rotate, then clean history. Deleting the commit is not enough.

## .gitignore entries
Add to the project's `.gitignore`. Adjust `.mcp.json` to your case: ignore it if it holds tokens, or keep it committed and put secrets in environment variables.

```gitignore
# Claude Code local settings and memory
.claude/settings.local.json
CLAUDE.local.md

# Environment files (keep a .env.example without values)
.env
.env.*
!.env.example

# MCP config that carries tokens
.mcp.json

# Cluster and key material
kubeconfig
kubeconfig.*
*.kubeconfig
.kube/
*.pem
*.key
```

Files that are already tracked stay tracked after you edit `.gitignore`. Check with `git ls-files` and, if one is listed, remove it from the index with `git rm --cached <file>`, then treat its contents as leaked and rotate them.

## Pre-commit Gitleaks hook
Add to `.pre-commit-config.yaml` in the repo root. Botværk pins nothing: your project chooses and pins an exact Gitleaks release tag (or commit SHA) itself, looks up the current release when it adds the hook, and moves the pin through a reviewed PR (for example Dependabot or `pre-commit autoupdate`).

```yaml
repos:
  - repo: https://github.com/gitleaks/gitleaks
    rev: <exact Gitleaks release tag, chosen and pinned by your project>
    hooks:
      - id: gitleaks
```

Install and run:

```sh
pipx install pre-commit        # or: brew install pre-commit
pre-commit install             # enable the hook for this clone
pre-commit run gitleaks --all-files   # one-off scan of the working tree
```

Each contributor runs `pre-commit install` once per clone. A hook can be skipped locally, so keep the CI scan as the enforced control.

## What setup does with this
`/botvaerk:setup` checks which of these exist, lists the gaps for the owner, and offers to apply them. It never commits or pushes without a yes.
