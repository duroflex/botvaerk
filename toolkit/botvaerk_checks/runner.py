"""Discover checks, filter, apply waivers, run, report. CLI entry: main()."""
import argparse
import contextlib
import dataclasses
import importlib
import importlib.util
import os
import pkgutil
import sys

from . import checks as checks_pkg
from . import areas, report, roles, waivers
from botvaerk_forge import FORGES, ForgeError, ci, forge_name

from .config import KEYS, Config, ConfigError, Profile
from .api import Result, Status
from .context import load as load_context
from .context.local import trusted_root_from_merge_base


EVENTS = ("pr", "stage-move", "release", "weekly", "main-failure", "local")


class RunnerError(Exception):
    pass


class HardExit(SystemExit):
    """Project code called os._exit(); turned into a failure instead of ending the run with its code."""


@contextlib.contextmanager
def _no_hard_exit():
    real = os._exit

    def refuse(code=0):
        raise HardExit(f"os._exit({code}) called by check code")
    os._exit = refuse
    try:
        yield
    finally:
        os._exit = real


def _inside(path, root):
    real, base = os.path.realpath(path), os.path.realpath(root)
    return real == base or real.startswith(base + os.sep)


def _modules(project_dir, root=None):
    for m in pkgutil.iter_modules(checks_pkg.__path__):
        name = f"{checks_pkg.__name__}.{m.name}"
        try:
            mod = importlib.import_module(name)
        except Exception as e:
            raise RunnerError(f"cannot import builtin check '{name}': {type(e).__name__}: {e}") from e
        yield mod, False
    if project_dir and os.path.isdir(project_dir):
        if root and not _inside(project_dir, root):
            raise RunnerError(f"project check folder '{project_dir}' resolves outside the project root; remove the symlink")
        for name in sorted(os.listdir(project_dir)):
            if not name.endswith(".py") or name.startswith("_"):
                continue
            if root and not _inside(os.path.join(project_dir, name), root):
                raise RunnerError(f"project check '{name}' resolves outside the project root; remove the symlink")
            spec = importlib.util.spec_from_file_location(f"botvaerk_project_{name[:-3]}", os.path.join(project_dir, name))
            try:
                mod = importlib.util.module_from_spec(spec)
                with _no_hard_exit():
                    spec.loader.exec_module(mod)
            except KeyboardInterrupt:
                raise
            except BaseException as e:  # SystemExit at import must not end the run with its exit code
                raise RunnerError(f"cannot import project check '{name}': {type(e).__name__}: {e}") from e
            yield mod, True


def discover(project_dir=".botvaerk/checks", root=None):
    found = {}
    for mod, is_project in _modules(project_dir, root):
        for c in getattr(mod, "CHECKS", []):
            if is_project and not c.id.startswith("project."):
                raise RunnerError(f"project check id '{c.id}' must start with 'project.'")
            owner = getattr(c, "owner", None)
            if owner not in roles.ROLE_IDS:
                raise RunnerError(f"check '{c.id}' has owner {owner!r}; owner must be one of: {', '.join(sorted(roles.ROLE_IDS))}")
            host = getattr(c, "forge", None)
            if host is not None and host not in list(FORGES):   # a misspelled name would skip the check everywhere
                raise RunnerError(f"check '{c.id}' has forge {host!r}; forge must be one of: {', '.join(sorted(FORGES))}")
            if c.id in found:
                raise RunnerError(f"duplicate check id '{c.id}'")
            found[c.id] = c
    return [found[k] for k in sorted(found)]


def _trusted_path(trusted_dir, path):
    if not trusted_dir:
        return None
    root = os.path.realpath(trusted_dir)
    full = os.path.realpath(os.path.join(root, path))
    return full if full == root or full.startswith(root + os.sep) else None


class TrustedView:
    """Context whose config and profile come from the trusted root; everything else is delegated."""

    def __init__(self, ctx, config, profile, trusted_dir=None, checks=None, data_root=None):
        self._ctx, self.config, self.profile = ctx, config, profile
        self.trusted_dir = trusted_dir
        self.has_trusted_root = bool(trusted_dir)
        self.checkout_roots = [r for r in (data_root, *getattr(ctx, "checkout_roots", ())) if r]  # every directory the PR could have written
        self.trusted_checks = {c.id: c for c in checks or ()}  # every check the runner discovered from the trusted root

    def trusted_read(self, path):
        """Text of `path` at the trusted (base) root, or None. Never the PR head."""
        full = _trusted_path(self.trusted_dir, path)
        if not full or not os.path.isfile(full):
            return None
        try:
            with open(full, encoding="utf-8") as f:
                return f.read()
        except (OSError, UnicodeDecodeError):
            return None

    def trusted_list(self, prefix):
        """Sorted repo-relative files under `prefix` at the trusted root."""
        base = _trusted_path(self.trusted_dir, prefix)
        if not base or not os.path.isdir(base):
            return []
        root = os.path.realpath(self.trusted_dir)
        return sorted(os.path.relpath(os.path.join(d, f), root).replace(os.sep, "/")
                      for d, _, fs in os.walk(base) for f in fs)

    def __getattr__(self, name):
        return getattr(self._ctx, name)


def _fail(check_id, finding, evidence=""):
    return Result(check_id, Status.FAIL, (finding,), evidence)


def run_check(check, ctx):
    unfit = ctx.config.does_not_fit(check.id)
    if unfit:
        return Result(check.id, Status.SKIP, (f"does not fit this project: {unfit}",))
    only_on = getattr(check, "forge", None)   # a check that judges one host's own files or features
    if only_on and only_on != forge_name(configured=ctx.config.forge):
        return Result(check.id, Status.SKIP, (f"only for projects on {only_on}",))
    reason, notes = waivers.find(check.id, ctx.config, ctx.label_events, ctx.labels)
    if reason:
        return Result(check.id, Status.WAIVED, (), "; ".join([f"waived: {reason}", *notes]))
    draft_param = ctx.config.skip_on_draft(check.id)
    if not isinstance(draft_param, bool):
        return _fail(check.id, f"config error: param 'skip_on_draft' of {check.id} must be true or false, got {draft_param!r}")
    try:
        if draft_param and (ctx.pr or {}).get("draft"):
            return Result(check.id, Status.SKIP, ("PR is a draft",), "; ".join(notes))
        with _no_hard_exit():
            r = check.run(ctx)
        if not isinstance(r, Result):
            r = _fail(check.id, f"check crashed: returned {type(r).__name__}, not Result")
        elif r.check_id != check.id:
            r = _fail(check.id, f"check returned a Result for '{r.check_id}', not '{check.id}'", r.evidence)
        elif not isinstance(r.status, Status):
            r = _fail(check.id, f"check returned status {r.status!r}, not a Status", r.evidence)
        elif r.status is Status.SKIP and not any(f.strip() for f in r.findings):
            r = Result(r.check_id, Status.FAIL, ("check skipped without a reason",), r.evidence)
    except (KeyboardInterrupt, ForgeError):
        raise  # a failed API call is a usage/infra error (exit 2), not a verdict on the check
    except BaseException as e:  # a crashing check (even SystemExit) must fail the run, never pass it
        r = _fail(check.id, f"check crashed: {type(e).__name__}: {e}")
    if notes:
        r = dataclasses.replace(r, evidence="; ".join(filter(None, [r.evidence, *notes])))
    return r


def select(all_checks, event=None, stage=None, only=None):
    """`only` is one check id or a comma list of ids."""
    ids = {i.strip() for i in only.split(",")} if only else None
    return [c for c in all_checks
            if (not event or event in c.events) and (not stage or c.stage == stage) and (not ids or c.id in ids)]


def _doc_para(obj):
    doc = (obj.__doc__ or sys.modules[type(obj).__module__].__doc__ or "").strip()
    return " ".join(doc.split("\n\n")[0].split())


def lint_qa_report(path, issue_file=None, pr_body_file=None):
    """Run the validate.qa-report rules and the merge-gate QA rules on a comment file; print one finding per line, exit 1 on any."""
    from botvaerk_gate import merge_gate
    from .lib import gates
    try:
        with open(path, encoding="utf-8") as f:
            body = f.read()
        issue = pr_body = None
        if issue_file:
            with open(issue_file, encoding="utf-8") as f:
                issue = {"body": f.read()}
        if pr_body_file:
            with open(pr_body_file, encoding="utf-8") as f:
                pr_body = f.read()
    except OSError as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    errs = gates.qa_summary(issue, [{"body": body}], pr_body)["errs"]
    if not (issue_file or pr_body_file):
        errs = [e for e in errs if "Built by" not in e]
    # the merge gate must accept it too; drop what the rules above already said and Built by without a PR body
    merge = merge_gate.check_qa(pr_body or "", [{"body": body, "author_association": "OWNER"}], issue=issue)
    for e in merge:
        if ("Built by" in e and pr_body is None) or ("QA by" in e and any("QA by" in x for x in errs)) \
                or (("Overall" in e or "Verdict" in e) and any("Overall" in x for x in errs)):
            continue
        if e not in errs and e.removeprefix("the latest ") not in errs:
            errs.append(e)
    problem = merge_gate.reviewed_format_problem(body)
    if problem and problem not in errs:
        errs.append(problem)
    print("\n".join(errs) if errs else "QA report lint: no findings")
    return 1 if errs else 0


def main(argv=None):
    p = argparse.ArgumentParser(prog="botvaerk_checks")
    p.add_argument("--project-checks", default=".botvaerk/checks")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--event", required=True, choices=EVENTS)
    r.add_argument("--stage")
    r.add_argument("--only", help="check id, or several separated by commas")
    r.add_argument("--format", choices=["md", "json"], default="md")
    r.add_argument("--context", default="fixture", choices=["fixture", "forge", "github", "local"])
    r.add_argument("--fixture")
    r.add_argument("--repo", help="OWNER/NAME (github context)")
    r.add_argument("--pr", type=int, help="PR number (github context)")
    r.add_argument("--base", help="base ref for the merge-base (local context, default origin/main)")
    r.add_argument("--body-file", help="file holding the PR body (local context)")
    r.add_argument("--trusted-root", help="base checkout: rules, config, profile and project checks come only from here")
    r.add_argument("--data-root", help="head checkout: data only, never imported")
    sub.add_parser("list")
    q = sub.add_parser("lint-qa-report", help="lint a draft '### QA report' comment before posting it")
    q.add_argument("file")
    q.add_argument("--issue-file", help="file holding the issue body (test plan, Built by); without it independence is not checked")
    q.add_argument("--pr-body-file", help="file holding the PR body (Built by line); without it the merge gate's Built by check is skipped")
    e = sub.add_parser("explain")
    e.add_argument("id")
    areas.add_arguments(sub.add_parser("areas", help="list, look up, measure and claim CODEOWNERS areas"))
    a = p.parse_args(argv)
    if a.cmd == "lint-qa-report":
        return lint_qa_report(a.file, a.issue_file, a.pr_body_file)
    if a.cmd == "areas":
        return areas.main(a)
    stack = contextlib.ExitStack()  # owns any temp trusted root; closed on every exit path
    try:
        trusted = getattr(a, "trusted_root", None)
        if a.cmd == "run" and a.context == "local" and not trusted:
            # Local runs must not judge themselves either: rules come from the merge-base, not the working tree.
            trusted = stack.enter_context(trusted_root_from_merge_base(a.base or "origin/main"))
        if a.cmd == "run" and a.event == "pr" and not trusted:
            print("error: --event pr requires --trusted-root", file=sys.stderr)
            return 2
        project_dir = os.path.join(trusted, ".botvaerk", "checks") if trusted else a.project_checks
        all_checks = discover(project_dir)
        if a.cmd == "list":
            for c in all_checks:
                print(f"{c.id}\t{c.stage}\t{c.owner}\t{','.join(sorted(c.events))}")
            return 0
        if a.cmd == "explain":
            c = next((c for c in all_checks if c.id == a.id), None)
            if not c:
                print(f"error: unknown check '{a.id}'", file=sys.stderr)
                return 2
            print(f"id: {c.id}\nstage: {c.stage}\nowner: {c.owner}\nevents: {', '.join(sorted(c.events))}\n"
                  f"requires: {', '.join(sorted(c.requires))}\n"
                  + (f"forge: {c.forge}\n" if getattr(c, "forge", None) else "") + f"\n{_doc_para(c)}")
            return 0
        config = None
        if trusted:   # before the context: the trusted config names the code host
            base = os.path.join(trusted, ".botvaerk")
            config = Config.load(os.path.join(base, "config.json"))
            if config.unknown_keys:
                print(f"note: ignoring unknown config key(s): {', '.join(config.unknown_keys)} "
                      f"(known: {', '.join(sorted(KEYS))})", file=sys.stderr)
        forge = forge_name(configured=config.forge if config else None)   # an unknown name stops the run here
        ctx = load_context(a.context, fixture=a.fixture, repo=a.repo, pr=a.pr, base=a.base,
                           body_file=a.body_file, data_root=a.data_root, forge=forge)
        if trusted:
            ctx = TrustedView(ctx, config, Profile.load(os.path.join(base, "profile.md")),
                              trusted_dir=trusted, checks=all_checks, data_root=a.data_root)
        selected = select(all_checks, a.event, a.stage, a.only)
        if not selected:
            print(f"error: no checks selected (event={a.event}, stage={a.stage}, only={a.only})", file=sys.stderr)
            return 2
        results = [run_check(c, ctx) for c in selected]
    except (RunnerError, ConfigError, ValueError, OSError, ForgeError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    finally:
        stack.close()
    owners = {c.id: c.owner for c in all_checks}
    md = report.markdown(results, owners)
    print(report.as_json(results, owners) if a.format == "json" else md)
    ci.write_summary(md)
    return 1 if any(x.status is Status.FAIL for x in results) else 0
