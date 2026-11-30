"""Command line interface.

    python -m chamberlog convert export.csv mapping.json -o canonical.csv [--vpd]
    python -m chamberlog suggest export.csv --timezone America/Los_Angeles --chamber GC-01 -o mapping.json
    python -m chamberlog validate canonical.csv
    python -m chamberlog variables
"""
from __future__ import annotations

import argparse
import json

import pandas as pd

from .core import add_vpd, from_wide, read_csv, validate, write_csv
from .vocab import VARIABLES


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="chamberlog")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("convert", help="convert a wide controller export to the canonical format")
    c.add_argument("source"); c.add_argument("mapping"); c.add_argument("-o", "--output", required=True)
    c.add_argument("--vpd", action="store_true", help="append vapor pressure deficit")
    g = sub.add_parser("suggest", help="draft a mapping file from column headers; review before use")
    g.add_argument("source"); g.add_argument("--timezone", required=True); g.add_argument("--chamber", required=True)
    g.add_argument("-o", "--output", required=True)
    r = sub.add_parser("report", help="write an operator report with statistics and alerts")
    r.add_argument("path"); r.add_argument("-o", "--output", required=True); r.add_argument("--limits")
    r.add_argument("--title", default="Chamber report")
    r.add_argument("--leak-variable"); r.add_argument("--leak-ambient", type=float)
    r.add_argument("--leak-start"); r.add_argument("--leak-end")
    sv = sub.add_parser("serve", help="run the telemetry service (token from the CHAMBERLOG_TOKEN environment variable)")
    sv.add_argument("--db", required=True); sv.add_argument("--limits"); sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8080)
    v = sub.add_parser("validate", help="check a canonical file")
    v.add_argument("path")
    sub.add_parser("variables", help="list the controlled vocabulary")
    a = p.parse_args(argv)

    if a.command == "serve":
        from .server import serve
        return serve(a.db, a.limits, a.host, a.port)
    if a.command == "variables":
        for var in VARIABLES.values():
            print(f"{var.name:20s} {var.unit:10s} {var.description}")
        return 0
    if a.command == "suggest":
        from .suggest import suggest_mapping
        mapping, notes = suggest_mapping(pd.read_csv(a.source), a.timezone, a.chamber)
        with open(a.output, "w", encoding="utf-8") as fh:
            json.dump(mapping, fh, indent=2, ensure_ascii=False)
        print(f"wrote {a.output} with {len(mapping['columns'])} mapped columns; review it before converting")
        for note in notes:
            print(f"NOTE {note}")
        return 0
    if a.command == "report":
        from .report import render_html, summarize
        limits = None
        if a.limits:
            with open(a.limits, encoding="utf-8") as fh:
                limits = json.load(fh)
        leak = None
        if a.leak_variable:
            if a.leak_ambient is None:
                p.error("--leak-ambient is required with --leak-variable")
            leak = {"variable": a.leak_variable, "ambient": a.leak_ambient}
            if a.leak_start:
                leak["start"] = a.leak_start
            if a.leak_end:
                leak["end"] = a.leak_end
        rep = summarize(read_csv(a.path), limits, leak=leak)
        with open(a.output, "w", encoding="utf-8") as fh:
            fh.write(render_html(rep, a.title))
        print(f"wrote {a.output}: {len(rep.summary)} variables, {len(rep.alerts)} alert(s)")
        for alert in rep.alerts:
            print(f"ALERT {alert}")
        return 0
    if a.command == "validate":
        errors = validate(read_csv(a.path))
        for e in errors:
            print(f"ERROR {e}")
        print(f"{len(errors)} error(s)")
        return 1 if errors else 0
    with open(a.mapping, encoding="utf-8") as fh:
        mapping = json.load(fh)
    df = from_wide(pd.read_csv(a.source), mapping)
    if a.vpd:
        df = add_vpd(df)
    write_csv(df, a.output)
    counts = df["qc"].value_counts().to_dict()
    print(f"wrote {len(df)} readings to {a.output}: {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
