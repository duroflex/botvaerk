"""`PYTHONPATH=toolkit python3 -m botvaerk_kanban column|metrics|alerts ...`

column   --labels a,b --state open|closed          print the Project Status column
metrics  --issue N | --events FILE.json            print stage, lead and blocked time
alerts   --issue N | --events FILE.json [--blocked-hours H] [--stage-hours build=120,validate=48]
         print the alert comment (empty output = nothing to say)
`--issue` reads the timeline from the forge (GitHub: the `gh` CLI, GH_TOKEN, GITHUB_REPOSITORY).
"""
import argparse
import json
import sys
from datetime import datetime, timezone

from . import alerts, metrics, mover


def _events(args):
    if args.events:
        with open(args.events, encoding="utf-8") as f:
            return metrics.normalize(json.load(f))
    from botvaerk_forge import open_forge
    return metrics.fetch_events(open_forge(), args.issue)


def _stage_hours(text):
    out = {}
    for part in filter(None, (text or "").split(",")):
        name, _, hours = part.partition("=")
        if name.strip() not in metrics.STAGES or not hours.strip().isdigit():
            raise SystemExit(f"--stage-hours: {part!r} must look like build=120 (stages: {', '.join(metrics.STAGES)})")
        out[name.strip()] = int(hours)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="botvaerk_kanban", description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("column")
    c.add_argument("--labels", default="")
    c.add_argument("--state", default="open", choices=("open", "closed"))
    for name in ("metrics", "alerts"):
        p = sub.add_parser(name)
        p.add_argument("--issue", type=int)
        p.add_argument("--events", help="timeline JSON file instead of the API")
        if name == "alerts":
            p.add_argument("--blocked-hours", type=int, default=alerts.DEFAULT_BLOCKED_HOURS)
            p.add_argument("--stage-hours", default=None)
    args = ap.parse_args(argv)
    if args.cmd == "column":
        print(mover.column_for([x.strip() for x in args.labels.split(",") if x.strip()], args.state))
        return 0
    if not args.issue and not args.events:
        ap.error("give --issue or --events")
    events = _events(args)
    now = datetime.now(timezone.utc)
    if args.cmd == "metrics":
        print(metrics.report(metrics.compute(events, now)))
    else:
        hours = {**alerts.DEFAULT_STAGE_HOURS, **_stage_hours(args.stage_hours)}
        text = alerts.comment(alerts.find(events, now, args.blocked_hours, hours))
        if text:
            print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
