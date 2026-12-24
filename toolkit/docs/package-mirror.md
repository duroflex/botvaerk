# Package mirror

Install a project's locked packages from its own copy of them, so the installing machine needs no access to the public package registries. Python standard library only; `npm` and `pip` do the installing.

## Commands

```
python3 toolkit/botvaerk_packages.py plan package-lock.json requirements.txt
python3 toolkit/botvaerk_packages.py collect --out mirror --platform manylinux_2_28_x86_64 --python-version 3.13 package-lock.json requirements.txt
python3 toolkit/botvaerk_packages.py npm-ci --from mirror --dir app
python3 toolkit/botvaerk_packages.py pip-install --from release:owner/repo@packages/v1 -r requirements.txt -- --target site
```

- `plan` prints the files the locks need, as JSON: name, version, hashes, and for npm the file name, URL and `os`/`cpu`/`optional`.
- `collect` needs the public registries (run it by hand in a workflow, for example). It writes the files and `SHA256SUMS` into `--out`, and nothing unless every file matches its lock. `--platform` (repeatable) and `--python-version` describe the machine that will install; pip needs them.
- `npm-ci` checks the files against `package-lock.json` (or `npm-shrinkwrap.json`), serves them on `127.0.0.1` and runs `npm ci --ignore-scripts` with a temporary cache.
- `pip-install` checks the files against the requirements file and runs `python -m pip install --no-index --require-hashes --only-binary=:all:` with the Python that runs the script.
- Arguments after `--` go to `npm` or `pip`.

A refusal is one line on stderr naming the package and what to do, with exit code 1.

## Release as the source

Upload the files of the collect folder to a published GitHub release, for example in the same workflow: `gh release upload <tag> mirror/*`. `--from release:<owner>/<repo>@<tag>` then reads it over the REST API (release by tag, assets by id). The tag may contain slashes; its characters are limited to letters, digits and `._+@=,/-`, and an owner, repo or tag part that is empty, `.` or `..` is refused. Set `GH_TOKEN` or `GITHUB_TOKEN` for a private repository (for example `GH_TOKEN=$(gh auth token)`); the token is not sent along when GitHub redirects the download to another host.

## File names

The same names in a folder and as release assets:

- pip: the wheel's own file name.
- npm: `<name>-<version>.<first 16 hex digits of the sha512>.tgz`, where `@scope/name` is written `scope__name` and any other character outside `A-Za-z0-9._-` is `_`. The hash keeps two packages from sharing a name.

## What it accepts

- npm: `lockfileVersion` 2 or 3; every package from `https://registry.npmjs.org/` with a `sha512` integrity (old lock entries with only `sha1` must be regenerated). Bundled dependencies travel inside their parent's tarball.
- pip: every requirement is `name==version` with `--hash=sha256:`. The only option lines allowed are `--require-hashes`, `--only-binary` and `--index-url https://pypi.org/simple`.
- Refused: `git`, `file:`, URL and path dependencies, other registries, npm `link: true` entries, and two npm entries with the same URL but a different `integrity`. That includes **npm workspaces**: their packages are local folders the mirror has no hash for.

## Limits

- It does not itself prevent anyone or anything from using a public registry. It only makes installing without one possible; closing that access is up to the environment.
- `npm-ci` runs no install scripts. A package that needs one (for a native build or a download) has to be built separately, for example with `npm rebuild`.
- Every file in an npm lock is collected and required, including optional dependencies for other platforms; npm installs only the ones that fit the machine.
- pip reads environment markers (`; sys_platform == "win32"`) on the machine that runs it, not for `--platform`. Run `collect` on the same operating system as the installing machine when the requirements have markers. A requirement with a marker and no file is left to pip to judge.
- Wheels only: a package without a wheel for the platform cannot be mirrored. A wheel whose name has `+` or `!` is refused, because a release asset may not keep the name.
- What is in the lock is trusted: the mirror checks that the files are the locked ones, not that they are safe.
