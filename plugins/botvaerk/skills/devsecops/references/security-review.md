# Security review checklist and finding format

Defensive review aid for `devsecops` and `reviewer`. Walk only the areas the change touches. Each line is a question; a "no" or "unknown" is a finding candidate. Ideas learned from two MIT-licensed public security-review skills (see CHANGELOG); nothing is copied.

## Checklist by area

### Authentication and authorisation
- Every protected route and action checks identity and permission on the server, on the exact resource, not only in the UI.
- An owner or tenant field on a record is not isolation: the query, key or policy itself must bind it, on every read and write path (lists, counts, bulk, background jobs, admin, import).
- Tokens are verified for signature, expected algorithm, issuer, audience and expiry; sessions rotate on login and privilege change and end on logout or revocation.
- Redirect targets, callback state and request-derived URLs and hosts are trusted only from an allowlist.
- Cookie-authenticated state changes have an anti-forgery control.

### Input and output
- Every external input has a schema (type, size, range), allowlist over blocklist; uploads limited by size, type and extension.
- Queries use parameters; shell, file and URL sinks receive validated values.
- Errors shown to users are generic; detail stays in server logs. Expensive or abusable endpoints have rate and size limits.

### Secrets
- None in code, fixtures, images, build context, logs or process arguments; stored outside the repo; each has scope, owner, expiry. A reference to a secret is not a leak; a reader who should not see it is.

### Data lifecycle
- Derived copies (search index, cache, embeddings, analytics, exports, backups, logs) carry the same access and retention rules as the source.
- Deletion and revocation reach those copies; exports and restores re-check authority per item and treat archive contents as untrusted.
- Migrations give old records the new owner, access and retention fields.

### Supply chain and release
- Dependencies and CI actions pinned and from the intended registry; lockfile committed; build context excludes local config and credentials.
- Tests, signature and publish refer to the same immutable digest, not a mutable tag.
- Workflows run with the narrowest token; code from forks or comments never runs with secrets.

### Cloud and deployment
- Judge the rendered, final configuration per environment (defaults, overlays, flags), not the base manifest alone.
- Each workload identity maps to specific operations and resources; admin, debug and metrics ports are not reachable from lower-trust networks; every deployment route gets the same admission and hardening rules.

### AI use
- Model output, memory, retrieved text and tool descriptions are untrusted input; a prompt instruction is not an access control.
- Tool handlers re-check the requesting person's permission on the named resource and validate arguments; delegated agents get the least authority; per-request budgets cap loops and spend.
- Retrieval and caches are filtered by owner in the query itself; an approval covers the exact action shown.

## Finding format
Each finding states:
- **Severity** (high, medium, low) from likelihood times impact; never above what the evidence shows.
- **Where** file and line, and the data or entry point that reaches it.
- **Evidence** what was read or observed; mark it "confirmed" only with pasted output or a test, otherwise "needs checking" plus the missing fact and who can supply it.
- **Fix** one specific change, and the check that would block it next time.
- **Proof required** the output or test that shows the fix works.
A missing header, flag or limit alone is a hardening note, not a finding, unless something wrong is accepted or exposed. Say plainly what was not reviewed.
