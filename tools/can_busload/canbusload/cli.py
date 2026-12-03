"""Command line interface.

  can_busload analyze  INPUT [INPUT ...] [-o report.xlsx] [options]
  can_busload template [-o CAN_BusLoad_Template.xlsx]

INPUT: .xlsx/.xlsm/.xls/.csv/.dbc file, a directory (all supported files in
it) or a glob pattern.  Append '@BUS' to put every message of that file on
bus BUS, e.g.  powertrain.dbc@CAN1  io_nodes.xlsx@CAN1
"""
from __future__ import annotations

import argparse
import datetime as _dt
import glob
import json
import os
import sys

from . import __version__
from .analysis import INF, Options, analyse, prepare
from .dbc import load_dbc
from .model import Dataset
from .report import console_summary, write_report
from .table_io import load_table, parse_rate
from .template import write_template

SUPPORTED = (".dbc", ".xlsx", ".xlsm", ".xls", ".csv")


def _expand_inputs(specs):
    out = []
    for spec in specs:
        path, bus = spec, None
        if "@" in spec and not os.path.exists(spec):
            path, bus = spec.rsplit("@", 1)
        if os.path.isdir(path):
            files = sorted(f for f in glob.glob(os.path.join(path, "*"))
                           if f.lower().endswith(SUPPORTED))
        elif any(ch in path for ch in "*?["):
            files = sorted(glob.glob(path))
        else:
            files = [path]
        files = [f for f in files if not os.path.basename(f).startswith("~$")]
        if not files:
            raise SystemExit(f"error: no input files match {path!r}")
        out += [(f, bus) for f in files]
    return out


def _rate_args(values, what):
    per_bus = {}
    for v in values or []:
        if "=" in v:
            b, r = v.split("=", 1)
        else:
            b, r = "*", v
        try:
            per_bus[b.strip()] = parse_rate(r)
        except ValueError as e:
            raise SystemExit(f"error: {what}: {e}")
    return per_bus


def cmd_analyze(a) -> int:
    ds = Dataset()
    for path, bus in _expand_inputs(a.inputs):
        if not os.path.isfile(path):
            raise SystemExit(f"error: file not found: {path}")
        bus = a.bus or bus
        ds.inputs.append(os.path.basename(path) + (f"@{bus}" if bus else ""))
        try:
            if path.lower().endswith(".dbc"):
                load_dbc(path, ds, bus)
            else:
                load_table(path, ds, bus, id_hex=not a.id_decimal)
        except Exception as e:     # keep going with the other files
            ds.error(os.path.basename(path), f"cannot read file: {e}")

    opt = Options(warn_pct=a.warn, limit_pct=a.limit, expand_tp=not a.no_tp,
                  dedupe=not a.keep_duplicates)
    rates = _rate_args(a.bitrate, "--bitrate")
    drates = _rate_args(a.data_bitrate, "--data-bitrate")
    opt.bitrate_override = {k: v for k, v in rates.items()}
    opt.data_bitrate_override = drates
    prepare(ds, opt)
    results = analyse(ds)
    if not results:
        print(console_summary(ds, results))
        print("error: no messages found", file=sys.stderr)
        return 2

    out = a.output
    if not out:
        first = _expand_inputs(a.inputs)[0][0]
        out = os.path.join(os.path.dirname(os.path.abspath(first)),
                           f"busload_report_{_dt.datetime.now():%Y%m%d_%H%M%S}.xlsx")
    write_report(out, ds, results, " ".join(sys.argv[1:]))
    print(console_summary(ds, results))
    print(f"\nReport: {out}")
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(_to_json(ds, results), f, indent=2, ensure_ascii=False)
        print(f"JSON:   {a.json}")
    if a.fail_on_ng and any(r.status == "NG" for r in results):
        return 1
    return 0


def _to_json(ds, results):
    def num(v):
        return None if v is None else ("inf" if v == INF else v)
    return {
        "buses": [{
            "name": br.bus.name, "bitrate": br.bus.bitrate, "data_bitrate": br.bus.data_bitrate,
            "load_min_pct": br.load_min_pct, "load_max_pct": br.load_max_pct,
            "status": br.status, "deadline_misses": br.misses, "by_protocol": br.by_protocol,
            "messages": [{
                "name": r.msg.name, "id": r.msg.id_hex, "protocol": r.msg.protocol,
                "rank": r.rank, "payload": r.msg.payload, "period_ms": r.msg.rate_period_ms,
                "bits_max": r.bits_max, "load_max_pct": r.load_max_pct,
                "wcrt_ms": num(r.wcrt_ms), "deadline_ms": r.deadline_ms, "status": r.status,
            } for r in br.messages]} for br in results],
        "issues": [vars(i) for i in ds.issues],
    }


def cmd_template(a) -> int:
    write_template(a.output)
    print(f"Template written: {a.output}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="can_busload",
                                description="CAN / CAN FD bus load and message timing analysis "
                                            "for Excel/CSV/DBC inputs (CAN, CANopen, J1939 mixed).")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")

    an = sub.add_parser("analyze", help="calculate bus load / response times",
                        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    an.add_argument("inputs", nargs="+", help="input files/directories/globs, optional @BUS suffix")
    an.add_argument("-o", "--output", help="report .xlsx (default: busload_report_<time>.xlsx "
                                           "next to the first input)")
    an.add_argument("--bitrate", action="append", metavar="[BUS=]RATE",
                    help="nominal bit rate, e.g. 500k, 250000, CAN2=1M. Without BUS= it applies "
                         "to all buses and overrides file values. Default when unknown: 500k")
    an.add_argument("--data-bitrate", action="append", metavar="[BUS=]RATE",
                    help="CAN FD data-phase bit rate, e.g. 2M or CAN2=4M")
    an.add_argument("--bus", help="put all inputs on this one bus (merge everything)")
    an.add_argument("--warn", type=float, default=50.0, help="default warning load %% (50)")
    an.add_argument("--limit", type=float, default=70.0, help="default limit load %% (70)")
    an.add_argument("--id-decimal", action="store_true",
                    help="plain numbers in the CAN ID / PGN columns are decimal (default: hex)")
    an.add_argument("--no-tp", action="store_true",
                    help="do not expand J1939 PGs > 8 bytes into TP.CM/TP.DT frames")
    an.add_argument("--keep-duplicates", action="store_true",
                    help="count identical definitions of the same ID from several files")
    an.add_argument("--json", help="also write the results as JSON")
    an.add_argument("--fail-on-ng", action="store_true", help="exit code 1 if a bus is NG (for CI)")
    an.set_defaults(func=cmd_analyze)

    tp = sub.add_parser("template", help="write the Excel input template")
    tp.add_argument("-o", "--output", default="CAN_BusLoad_Template.xlsx")
    tp.set_defaults(func=cmd_template)

    argv = sys.argv[1:] if argv is None else argv
    # drag & drop convenience: files without a sub-command -> analyze
    if argv and argv[0] not in ("analyze", "template", "-h", "--help", "--version"):
        argv = ["analyze"] + list(argv)
    a = p.parse_args(argv)
    if not getattr(a, "func", None):
        p.print_help()
        return 0
    return a.func(a)
