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
from . import report, waivers
from .api import Result, Status
from .context import load as load_context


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
        try:
            with _no_hard_exit():
                items = [(c, c.id) for c in getattr(mod, "CHECKS", [])]
        except KeyboardInterrupt:
            raise
        except BaseException as e:
            raise RunnerError(f"cannot read CHECKS of '{mod.__name__}': {type(e).__name__}: {e}") from e
        for c, cid in items:
            if is_project and not cid.startswith("project."):
                raise RunnerError(f"project check id '{cid}' must start with 'project.'")
            if cid in found:
                raise RunnerError(f"duplicate check id '{cid}'")
            found[cid] = c
    return [found[k] for k in sorted(found)]


def run_check(check, ctx):
    reason, notes = waivers.find(check.id, ctx.config, getattr(ctx, "label_events", []))
    if reason:
        return Result(check.id, Status.WAIVED, (), f"waived: {reason}")
    try:
        with _no_hard_exit():
            r = check.run(ctx)
        if not isinstance(r, Result):
            raise TypeError(f"returned {type(r).__name__}, not Result")
        if r.status is Status.SKIP and not any(f.strip() for f in r.findings):
            r = Result(r.check_id, Status.FAIL, ("check skipped without a reason",), r.evidence)
    except KeyboardInterrupt:
        raise
    except BaseException as e:  # a crashing or exiting check (SystemExit included) must fail the run, never pass it
        r = Result(check.id, Status.FAIL, (f"check crashed: {type(e).__name__}: {e}",))
    if notes:
        r = dataclasses.replace(r, evidence="; ".join(filter(None, [r.evidence, *notes])))
    return r


def select(all_checks, event=None, stage=None, only=None):
    return [c for c in all_checks
            if (not event or event in c.events) and (not stage or c.stage == stage) and (not only or c.id == only)]


def _doc_para(obj):
    doc = (obj.__doc__ or sys.modules[type(obj).__module__].__doc__ or "").strip()
    return " ".join(doc.split("\n\n")[0].split())


def main(argv=None):
    p = argparse.ArgumentParser(prog="botvaerk_checks")
    p.add_argument("--project-checks", default=".botvaerk/checks")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--event", required=True, choices=EVENTS)
    r.add_argument("--stage")
    r.add_argument("--only")
    r.add_argument("--format", choices=["md", "json"], default="md")
    r.add_argument("--context", default="fixture", choices=["fixture", "github", "local"])
    r.add_argument("--fixture")
    sub.add_parser("list")
    e = sub.add_parser("explain")
    e.add_argument("id")
    a = p.parse_args(argv)
    try:
        all_checks = discover(a.project_checks, root=os.path.dirname(os.path.dirname(os.path.abspath(a.project_checks))))
        if a.cmd == "list":
            for c in all_checks:
                print(f"{c.id}\t{c.stage}\t{','.join(sorted(c.events))}")
            return 0
        if a.cmd == "explain":
            c = next((c for c in all_checks if c.id == a.id), None)
            if not c:
                print(f"error: unknown check '{a.id}'", file=sys.stderr)
                return 2
            print(f"id: {c.id}\nstage: {c.stage}\nevents: {', '.join(sorted(c.events))}\n"
                  f"requires: {', '.join(sorted(c.requires))}\n\n{_doc_para(c)}")
            return 0
        ctx = load_context(a.context, fixture=a.fixture)
    except (RunnerError, ValueError, OSError) as ex:
        print(f"error: {ex}", file=sys.stderr)
        return 2
    selected = select(all_checks, a.event, a.stage, a.only)
    if not selected:
        print(f"error: no checks selected (event={a.event}, stage={a.stage}, only={a.only})", file=sys.stderr)
        return 2
    results = [run_check(c, ctx) for c in selected]
    md = report.markdown(results)
    print(report.as_json(results) if a.format == "json" else md)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(md)
    return 1 if any(x.status is Status.FAIL for x in results) else 0
