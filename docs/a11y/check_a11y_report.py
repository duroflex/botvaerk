#!/usr/bin/env python3
"""Gate on an axe-style JSON results file.

Usage: python3 check_a11y_report.py RESULTS.json [--max N]
Default: exit 1 if any violation has impact serious or critical.
With --max N: exit 1 if more than N violations of any impact exist.
Input: an object with a "violations" list, or a list of such objects (one per page).
Exit 0 = pass, 1 = gate failed, 2 = unreadable or malformed input.
"""
import argparse
import json
import sys

BLOCKING = ("serious", "critical")


def collect(data):
    """Return a flat list of (url, violation) from one results object or a list of them."""
    items = data if isinstance(data, list) else [data]
    out = []
    for res in items:
        if not isinstance(res, dict) or not isinstance(res.get("violations"), list):
            raise ValueError("expected an object with a 'violations' list")
        url = res.get("url", "")
        for v in res["violations"]:
            if not isinstance(v, dict):
                raise ValueError("violation is not an object")
            out.append((url, v))
    return out


def evaluate(data, max_count=None):
    """Return (counted, total): counted = violations that fail the gate."""
    found = collect(data)
    if max_count is None:
        counted = [(u, v) for u, v in found if v.get("impact") in BLOCKING]
    else:
        counted = found if len(found) > max_count else []
    return counted, found


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("results")
    p.add_argument("--max", type=int, default=None, dest="max_count")
    args = p.parse_args(argv)
    try:
        with open(args.results, encoding="utf-8") as f:
            data = json.load(f)
        counted, found = evaluate(data, args.max_count)
    except (OSError, ValueError) as e:
        print(f"::error::cannot read a11y results: {e}")
        return 2
    for url, v in counted:
        where = ", ".join(n.get("target", [""])[0] if isinstance(n.get("target"), list) and n.get("target") else ""
                          for n in v.get("nodes", []) if isinstance(n, dict))
        print(f"::error::a11y {v.get('impact', 'unknown')} {v.get('id', '?')}: "
              f"{v.get('help', '')} {url} {where}".rstrip())
    print(f"a11y: {len(found)} violation(s) total, {len(counted)} counted against the gate")
    return 1 if counted else 0


if __name__ == "__main__":
    sys.exit(main())
