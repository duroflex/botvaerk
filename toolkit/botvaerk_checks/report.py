"""Render results as a markdown table or JSON."""
import json

from .api import Status


def _cell(s):
    return s.replace("|", "\\|").replace("\n", " ")


def markdown(results):
    rows = ["| check | status | findings | evidence |", "|---|---|---|---|"]
    for r in results:
        rows.append(f"| {r.check_id} | {r.status.value} | {_cell('; '.join(r.findings))} | {_cell(r.evidence)} |")
    failed = sum(r.status is Status.FAIL for r in results)
    rows.append("")
    rows.append(f"{len(results)} checks, {failed} failed")
    return "\n".join(rows) + "\n"


def as_json(results):
    return json.dumps(
        [{"check_id": r.check_id, "status": r.status.value, "findings": list(r.findings), "evidence": r.evidence}
         for r in results],
        indent=2,
    )
