import contextlib
import io
import json
import os
import tempfile

from botvaerk_checks import runner


def fixture_file(d, data, name="f.json"):
    p = os.path.join(d, name)
    with open(p, "w") as f:
        json.dump(data, f)
    return p


def cli(*argv):
    """Run the CLI in-process; return (exit code, stdout)."""
    return cli3(*argv)[:2]


def cli3(*argv):
    """Run the CLI in-process; return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            rc = runner.main(list(argv))
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 2
    return rc, out.getvalue(), err.getvalue()


def pr(head_ref, body="", **extra):
    return {"pr": {"head_ref": head_ref, "body": body}, **extra}
