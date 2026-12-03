"""Excel report and console summary."""
from __future__ import annotations

import datetime as _dt
from collections import Counter
from typing import List

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .analysis import INF, BusResult
from .model import Dataset

HDR_FILL = PatternFill("solid", fgColor="1F3864")
HDR_FONT = Font(bold=True, color="FFFFFF")
TITLE_FONT = Font(bold=True, size=14, color="1F3864")
FILL = {"OK": PatternFill("solid", fgColor="C6EFCE"),
        "WARN": PatternFill("solid", fgColor="FFEB9C"),
        "NG": PatternFill("solid", fgColor="FFC7CE"),
        "MISS": PatternFill("solid", fgColor="FFC7CE"),
        "UNBOUNDED": PatternFill("solid", fgColor="FFC7CE"),
        "ERROR": PatternFill("solid", fgColor="FFC7CE"),
        "NO-RATE": PatternFill("solid", fgColor="EDEDED"),
        "INFO": PatternFill("solid", fgColor="DDEBF7")}
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _fmt_ms(v):
    if v is None:
        return None
    return "∞" if v == INF else round(v, 3)


def _table(ws, row, headers, rows, widths=None, status_cols=(), formats=None):
    for c, h in enumerate(headers, 1):
        cell = ws.cell(row, c, h)
        cell.fill, cell.font, cell.border = HDR_FILL, HDR_FONT, BORDER
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    for r, vals in enumerate(rows, row + 1):
        for c, v in enumerate(vals, 1):
            cell = ws.cell(r, c, v)
            cell.border = BORDER
            if formats and c in formats:
                cell.number_format = formats[c]
            if c in status_cols and v in FILL:
                cell.fill = FILL[v]
    if widths:
        for c, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(c)].width = w
    return row + len(rows)


def write_report(path: str, ds: Dataset, results: List[BusResult], cmdline: str = "") -> None:
    wb = Workbook()
    _summary(wb.active, ds, results, cmdline)
    _messages(wb.create_sheet("Messages"), results)
    _timing(wb.create_sheet("Timing"), results)
    _top(wb.create_sheet("Top Load"), results)
    _by_tx(wb.create_sheet("By ECU"), results)
    _issues(wb.create_sheet("Issues"), ds)
    wb.save(path)


def _summary(ws, ds, results, cmdline):
    ws.title = "Summary"
    ws["A1"] = "CAN Bus Load & Message Timing Report"
    ws["A1"].font = TITLE_FONT
    ws["A2"] = f"Generated {_dt.datetime.now():%Y-%m-%d %H:%M}   Inputs: " + ", ".join(ds.inputs)
    ws["A3"] = ("Bus load (%) = Σ FrameBits_i / (BitRate × Period_i) × 100.   "
                "Min = no bit stuffing, Max = worst-case bit stuffing (used for timing). "
                "Event frames use their minimum interval; without one they are not counted.")
    for c in ("A2", "A3"):
        ws[c].font = Font(italic=True, color="595959")
    headers = ["Bus", "Bit rate (kbit/s)", "Data bit rate (kbit/s)", "Bit rate source",
               "Messages", "Counted (with rate)", "Event w/o rate", "Frames/s",
               "Load min (%)", "Load max (%)", "Warn (%)", "Limit (%)",
               "Deadline misses", "Max WCRT (ms)", "Status"]
    rows = []
    for br in results:
        b = br.bus
        rows.append([b.name, b.bitrate / 1000, (b.data_bitrate or 0) / 1000 or None,
                     b.bitrate_source, len(br.messages), br.n_cyclic, br.n_event_unbounded,
                     round(br.frames_per_s, 1), round(br.load_min_pct, 2),
                     round(br.load_max_pct, 2), b.warn_pct, b.limit_pct, br.misses,
                     round(br.max_wcrt_ms, 3), br.status])
    end = _table(ws, 5, headers, rows,
                 widths=[16, 12, 12, 26, 10, 11, 10, 10, 11, 11, 9, 9, 10, 11, 9],
                 status_cols=(15,), formats={9: "0.00", 10: "0.00"})
    ws.row_dimensions[5].height = 32
    ws.freeze_panes = "A6"

    # load split per protocol
    protos = sorted({p for br in results for p in br.by_protocol})
    r0 = end + 2
    ws.cell(r0, 1, "Worst-case load by protocol (%)").font = Font(bold=True)
    prow = [[br.bus.name] + [round(br.by_protocol.get(p, 0), 2) for p in protos] for br in results]
    end2 = _table(ws, r0 + 1, ["Bus"] + protos, prow)

    if results:
        ch = BarChart()
        ch.type, ch.grouping, ch.overlap = "col", "clustered", 0
        ch.title, ch.y_axis.title = "Bus load (%)", "%"
        ch.y_axis.scaling.min = 0
        data = Reference(ws, min_col=9, max_col=10, min_row=5, max_row=5 + len(results))
        cats = Reference(ws, min_col=1, min_row=6, max_row=5 + len(results))
        ch.add_data(data, titles_from_data=True)
        ch.set_categories(cats)
        ch.height, ch.width = 7.5, 16
        ws.add_chart(ch, f"A{end2 + 3}")

        if len(protos) > 1:
            ch2 = BarChart()
            ch2.type, ch2.grouping, ch2.overlap = "col", "stacked", 100
            ch2.title = "Worst-case load by protocol (%)"
            data = Reference(ws, min_col=2, max_col=1 + len(protos), min_row=r0 + 1,
                             max_row=r0 + 1 + len(results))
            cats = Reference(ws, min_col=1, min_row=r0 + 2, max_row=r0 + 1 + len(results))
            ch2.add_data(data, titles_from_data=True)
            ch2.set_categories(cats)
            ch2.height, ch2.width = 7.5, 14
            ws.add_chart(ch2, f"I{end2 + 3}")

    n = Counter(i.level for i in ds.issues)
    r = end2 + 20
    ws.cell(r, 1, f"Issues: {n.get('ERROR', 0)} error(s), {n.get('WARN', 0)} warning(s) "
                  "- see sheet 'Issues'").font = Font(bold=True, color="C00000" if n.get("ERROR") else "000000")
    if cmdline:
        ws.cell(r + 1, 1, f"Command: {cmdline}").font = Font(italic=True, color="808080")


_MSG_HEAD = ["Bus", "Prio rank", "Message", "CAN ID", "Format", "Protocol", "Protocol info",
             "Transmitter", "Payload (B)", "FD", "BRS", "Send type", "Period (ms)",
             "Min interval (ms)", "Rate period (ms)", "Bits min", "Bits max",
             "C max (µs)", "Load min (%)", "Load max (%)", "Source", "Comment"]


def _messages(ws, results):
    rows = []
    for br in results:
        for r in br.messages:
            m = r.msg
            rows.append([m.bus, r.rank, m.name, m.id_hex, "EXT" if m.extended else "STD",
                         m.protocol, m.info, m.transmitter, m.payload,
                         "Y" if m.fd else "", "Y" if m.brs else "", m.send_type,
                         m.period_ms, m.min_interval_ms, m.rate_period_ms,
                         round(r.bits_min, 1), round(r.bits_max, 1), round(r.c_max_us, 2),
                         round(r.load_min_pct, 3), round(r.load_max_pct, 3), m.source,
                         m.comment or (f"TP of {m.derived_from}" if m.derived_from else "")])
    end = _table(ws, 1, _MSG_HEAD, rows,
                 widths=[12, 7, 28, 12, 7, 9, 34, 14, 8, 5, 5, 14, 9, 10, 10, 8, 8, 9, 9, 9, 30, 30],
                 formats={19: "0.000", 20: "0.000"})
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(_MSG_HEAD))}{max(end, 2)}"
    ws.row_dimensions[1].height = 30


def _timing(ws, results):
    head = ["Bus", "Prio rank", "Message", "CAN ID", "Protocol", "Transmitter", "C max (µs)",
            "Period T (ms)", "Jitter J (ms)", "Deadline D (ms)", "Blocking B (µs)",
            "WCRT R (ms)", "Slack D-R (ms)", "R / D (%)", "Status"]
    rows = []
    for br in results:
        for r in br.messages:
            m = r.msg
            rd = None
            if r.deadline_ms and r.wcrt_ms not in (None, INF):
                rd = round(r.wcrt_ms / r.deadline_ms * 100, 1)
            rows.append([m.bus, r.rank, m.name, m.id_hex, m.protocol, m.transmitter,
                         round(r.c_max_us, 2), m.rate_period_ms, m.jitter_ms or 0,
                         r.deadline_ms, round(r.blocking_us, 2), _fmt_ms(r.wcrt_ms),
                         _fmt_ms(r.slack_ms), rd, r.status])
    end = _table(ws, 1, head, rows, widths=[12, 7, 28, 12, 9, 14, 9, 9, 9, 10, 10, 10, 10, 9, 11],
                 status_cols=(15,))
    ws.freeze_panes = "D2"
    ws.auto_filter.ref = f"A1:O{max(end, 2)}"
    ws.row_dimensions[1].height = 30
    if end > 1:
        ws.conditional_formatting.add(f"N2:N{end}", CellIsRule(operator="greaterThan",
                                      formula=["80"], fill=FILL["WARN"]))


def _top(ws, results, n=20):
    head = ["Bus", "#", "Message", "CAN ID", "Protocol", "Transmitter", "Payload (B)",
            "Rate period (ms)", "Load max (%)", "Share of bus (%)", "Cumulative (%)"]
    rows = []
    for br in results:
        tot = br.load_max_pct or 1
        cum = 0.0
        for i, r in enumerate(sorted(br.messages, key=lambda x: -x.load_max_pct)[:n], 1):
            if r.load_max_pct <= 0:
                break
            cum += r.load_max_pct
            rows.append([br.bus.name, i, r.msg.name, r.msg.id_hex, r.msg.protocol,
                         r.msg.transmitter, r.msg.payload, r.msg.rate_period_ms,
                         round(r.load_max_pct, 3), round(r.load_max_pct / tot * 100, 1),
                         round(cum / tot * 100, 1)])
    end = _table(ws, 1, head, rows, widths=[12, 5, 28, 12, 9, 14, 9, 10, 10, 10, 11])
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:K{max(end, 2)}"


def _by_tx(ws, results):
    head = ["Bus", "Transmitter", "Messages", "Load max (%)", "Share of bus (%)"]
    rows = []
    for br in results:
        cnt = Counter(r.msg.transmitter or "(unknown)" for r in br.messages)
        for tx, load in sorted(br.by_tx.items(), key=lambda kv: -kv[1]):
            rows.append([br.bus.name, tx, cnt[tx], round(load, 3),
                         round(load / (br.load_max_pct or 1) * 100, 1)])
    end = _table(ws, 1, head, rows, widths=[14, 20, 10, 12, 12])
    ws.auto_filter.ref = f"A1:E{max(end, 2)}"


def _issues(ws, ds):
    order = {"ERROR": 0, "WARN": 1, "INFO": 2}
    rows = [[i.level, i.source, i.text] for i in sorted(ds.issues, key=lambda i: order[i.level])]
    end = _table(ws, 1, ["Level", "Source", "Message"], rows, widths=[8, 36, 110], status_cols=(1,))
    ws.auto_filter.ref = f"A1:C{max(end, 2)}"


# ---------------------------------------------------------------------------
def console_summary(ds: Dataset, results: List[BusResult]) -> str:
    lines = []
    w = max([len(r.bus.name) for r in results] + [3])
    lines.append(f"{'Bus':<{w}}  {'kbit/s':>7}  {'msgs':>5}  {'load min':>8}  {'load max':>8}  "
                 f"{'misses':>6}  {'maxWCRT':>9}  status")
    for br in results:
        rate = f"{br.bus.bitrate / 1000:g}" + (f"/{br.bus.data_bitrate / 1000:g}" if br.bus.data_bitrate else "")
        lines.append(f"{br.bus.name:<{w}}  {rate:>7}  {len(br.messages):>5}  "
                     f"{br.load_min_pct:>7.2f}%  {br.load_max_pct:>7.2f}%  {br.misses:>6}  "
                     f"{br.max_wcrt_ms:>7.3f}ms  {br.status}")
        if len(br.by_protocol) > 1:
            lines.append(" " * (w + 2) + "by protocol: " + ", ".join(
                f"{p} {v:.2f}%" for p, v in sorted(br.by_protocol.items())))
    n = Counter(i.level for i in ds.issues)
    lines.append(f"{n.get('ERROR', 0)} error(s), {n.get('WARN', 0)} warning(s)")
    for i in ds.issues:
        if i.level != "INFO":
            lines.append(f"  [{i.level}] {i.source}: {i.text}")
    return "\n".join(lines)
