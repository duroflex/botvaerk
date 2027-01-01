"""What a CI job tells a script, and how a script answers it. GitHub Actions is the only host behind it.

The host is the one `forge_name` gives: BOTVAERK_FORGE, else GitHub. `env` defaults to the process environment.
"""
import json
import os
import uuid

from botvaerk_forge import forge_name


class GitHubActions:
    VARS = {"repo": "GITHUB_REPOSITORY", "token": "GITHUB_TOKEN", "event_name": "GITHUB_EVENT_NAME",
            "event_path": "GITHUB_EVENT_PATH", "ref_name": "GITHUB_REF_NAME", "run_id": "GITHUB_RUN_ID",
            "workflow_ref": "GITHUB_WORKFLOW_REF", "summary": "GITHUB_STEP_SUMMARY", "output": "GITHUB_OUTPUT"}

    BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")

    @staticmethod
    def command(level, text, title=None):
        """A log command on one line: a newline in `text` cannot start a second command."""
        props = f" title={_escape(title).replace(':', '%3A').replace(',', '%2C')}" if title else ""
        return f"::{level}{props}::{_escape(text)}"


HOSTS = {"github": GitHubActions}


def _escape(text):
    return str(text).replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def _env(env):
    return os.environ if env is None else env


def _host(env=None):
    return HOSTS[forge_name(env=_env(env))]


def var(what, env=None):
    """The environment variable that holds `what` (a key of VARS), for messages that ask for it."""
    return _host(env).VARS[what]


def _get(what, env, default=""):
    return _env(env).get(var(what, env), default)


def repo(env=None):
    """The repository the job runs for, as "owner/name", or ""."""
    return _get("repo", env)


def token(env=None):
    return _get("token", env)


def event_name(env=None):
    return _get("event_name", env)


def event_path(env=None):
    """The file that holds the event that started the job, or ""."""
    return _get("event_path", env)


def event(path=None, env=None):
    """The event that started the job, read from `path` (default `event_path()`)."""
    with open(path or event_path(env), encoding="utf-8") as f:
        return json.load(f)


def ref_name(env=None):
    return _get("ref_name", env)


def run_id(env=None):
    return _get("run_id", env)


def workflow_ref(env=None):
    """"owner/repo/<workflow file>@ref" of the workflow that was started (also inside a reusable one), or ""."""
    return _get("workflow_ref", env)


def commit_bot(env=None):
    """(name, email) that a commit made by a CI job carries."""
    return _host(env).BOT


def _append(what, text, env):
    path = _get(what, env)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)
    return bool(path)


def write_summary(text, env=None):
    """Append `text` as it is to the job's summary page; False when the job has none."""
    return _append("summary", text, env)


def set_output(name, value, env=None):
    """Set a step output. A value of several lines is written between two copies of a random mark."""
    if not name or any(c in name for c in "=<\r\n"):
        raise ValueError(f"not an output name: {name!r}")
    value = str(value)
    if "\n" in value or "\r" in value:
        mark = f"EOF_{uuid.uuid4().hex}"
        return _append("output", f"{name}<<{mark}\n{value}\n{mark}\n", env)
    return _append("output", f"{name}={value}\n", env)


def _log(level, text, title, file):
    print(_host().command(level, text, title), file=file)


def group(title):
    """The log line that starts a folded block."""
    return _host().command("group", title)


def end_group():
    return _host().command("endgroup", "")


def error(text, title=None, file=None):
    _log("error", text, title, file)


def warning(text, title=None, file=None):
    _log("warning", text, title, file)
