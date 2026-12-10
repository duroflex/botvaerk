"""Render results as a markdown table or JSON. Never raises on malformed results."""
import json

from .api import Status


def _cell(s):
    return str(s).replace("|", "\\|").replace("\n", " ")


def _status(r):
    return str(getattr(r.status, "value", r.status))


def _findings(r):
    f = r.findings
    return [str(x) for x in (f if isinstance(f, (list, tuple)) else [f])]


def markdown(results, owners=None):
    owners = owners or {}
    rows = ["| check | owner | status | findings | evidence |", "|---|---|---|---|---|"]
    for r in results:
        rows.append(f"| {_cell(r.check_id)} | {_cell(owners.get(r.check_id, ''))} | {_cell(_status(r))} | {_cell('; '.join(_findings(r)))} | {_cell(r.evidence)} |")
    failed = sum(_status(r) == Status.FAIL.value for r in results)
    rows.append("")
    rows.append(f"{len(results)} checks, {failed} failed")
    return "\n".join(rows) + "\n"


def as_json(results, owners=None):
    owners = owners or {}
    return json.dumps(
        [{"check_id": str(r.check_id), "owner": str(owners.get(r.check_id, "")), "status": _status(r), "findings": _findings(r), "evidence": str(r.evidence)}
         for r in results],
        indent=2,
    )
