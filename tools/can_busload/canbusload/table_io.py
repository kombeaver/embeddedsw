"""Excel (.xlsx/.xlsm) and CSV message-table reader.

Sheet "Messages" (or any sheet with a recognisable header row) holds one row
per CAN frame; optional sheet "Buses" holds the bit rate of every bus.
Header names are matched loosely (case, blanks, units in brackets ignored) and
a few aliases are accepted - see COLUMNS.
"""
from __future__ import annotations

import csv
import os
import re
from typing import Dict, List, Optional

from .frame import FD_DLC_TO_LEN, fd_round_len
from .model import (Dataset, Message, PROTO_CAN, PROTO_CANOPEN, PROTO_J1939,
                    SEND_CYCLIC, SEND_CYCLIC_EVENT, SEND_EVENT)
from .protocols import (CANOPEN_OBJECTS, canopen_cob_id, canopen_decode,
                        canopen_object_name, j1939_build_id, j1939_decode, j1939_info)

COLUMNS = {
    "enable": ["enable", "enabled", "use", "active", "사용"],
    "bus": ["bus", "channel", "network", "busname", "버스", "채널"],
    "protocol": ["protocol", "proto", "프로토콜"],
    "name": ["messagename", "message", "name", "msgname", "메시지", "메시지명"],
    "id": ["canidhex", "canid", "id", "cobid", "identifier", "arbitrationid", "msgid"],
    "idformat": ["idformat", "frameformat", "idtype", "ide", "format"],
    "co_object": ["canopenobject", "canopenservice", "coobject", "object"],
    "node": ["nodeid", "node", "canopennode"],
    "prio": ["j1939priority", "priority", "prio"],
    "pgn": ["pgnhex", "pgn", "j1939pgn"],
    "sa": ["sourceaddress", "sourceaddr", "sa"],
    "da": ["destinationaddress", "destaddress", "da"],
    "payload": ["payloadbytes", "payload", "datalength", "length", "bytes", "size", "dlc"],
    "fd": ["canfd", "fd"],
    "brs": ["brs", "bitrateswitch"],
    "period": ["periodms", "period", "cycletimems", "cycletime", "cycle", "주기"],
    "send_type": ["sendtype", "txtype", "transmissiontype", "전송타입"],
    "min_interval": ["minintervalms", "mininterval", "inhibittimems", "inhibittime", "mindelayms"],
    "jitter": ["jitterms", "jitter"],
    "deadline": ["deadlinems", "deadline"],
    "transmitter": ["transmitter", "txnode", "sender", "ecu", "tx", "송신"],
    "frame_bits": ["framebitsoverride", "framebits", "bits"],
    "comment": ["comment", "note", "notes", "description", "비고"],
}
BUS_COLUMNS = {
    "bus": ["bus", "busname", "channel", "network", "버스"],
    "bitrate": ["bitratekbps", "nominalbitratekbps", "bitrate", "baudrate", "baudratekbps",
                "nominalbitrate", "arbitrationbitratekbps"],
    "data_bitrate": ["databitratekbps", "fddatabitratekbps", "databitrate", "fdbitrate"],
    "warn": ["warnpct", "warn", "warningpct", "warning"],
    "limit": ["limitpct", "limit", "maxloadpct", "maxload"],
    "description": ["description", "comment", "note"],
}


def norm(h) -> str:
    return re.sub(r"[^0-9a-z가-힣]", "", str(h or "").lower())


def map_header(row, spec) -> Dict[str, int]:
    keys = [norm(c) for c in row]
    out = {}
    for field, aliases in spec.items():
        for a in aliases:            # alias order = preference
            if a in keys and keys.index(a) not in out.values():
                out[field] = keys.index(a)
                break
    return out


# ---------------------------------------------------------------------------
# value parsing
# ---------------------------------------------------------------------------
def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def parse_int(v, hex_default: bool) -> Optional[int]:
    if _blank(v):
        return None
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, float):
        v = int(v) if v.is_integer() else v
    s = str(v).strip().replace("_", "").replace(" ", "")
    sl = s.lower()
    if sl.startswith("0x"):
        return int(sl[2:], 16)
    if sl.endswith("h") and re.fullmatch(r"[0-9a-f]+h", sl):
        return int(sl[:-1], 16)
    if sl.startswith("d:"):
        return int(sl[2:])
    if re.fullmatch(r"[0-9]+", sl):
        return int(sl, 16 if hex_default else 10)
    if re.fullmatch(r"[0-9a-f]+", sl):
        return int(sl, 16)
    raise ValueError(f"not a number: {v!r}")


def parse_ms(v) -> Optional[float]:
    if _blank(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().lower().replace(" ", "")
    m = re.fullmatch(r"([0-9]*\.?[0-9]+)(ms|s|us)?", s)
    if not m:
        raise ValueError(f"not a time: {v!r}")
    x = float(m.group(1))
    return x * {"s": 1000.0, "us": 0.001}.get(m.group(2), 1.0)


def parse_bool(v, default=False) -> bool:
    if _blank(v):
        return default
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("y", "yes", "1", "true", "o", "on", "x", "v", "✓", "예", "사용"):
        return True
    if s in ("n", "no", "0", "false", "off", "-", "아니오", "미사용"):
        return False
    raise ValueError(f"not Y/N: {v!r}")


def parse_rate(v) -> Optional[float]:
    """Bit rate: plain numbers < 10000 are kbit/s; accepts 500k, 1M, 500000."""
    if _blank(v):
        return None
    if isinstance(v, (int, float)):
        return float(v) * (1000 if v < 10000 else 1)
    s = str(v).strip().lower().replace(" ", "").replace("bit/s", "").replace("bps", "")
    m = re.fullmatch(r"([0-9]*\.?[0-9]+)([kmg]?)", s)
    if not m:
        raise ValueError(f"not a bit rate: {v!r}")
    x = float(m.group(1))
    mult = {"k": 1e3, "m": 1e6, "g": 1e9}.get(m.group(2))
    if mult is None:
        mult = 1000 if x < 10000 else 1
    return x * mult


def parse_protocol(v) -> Optional[str]:
    if _blank(v):
        return None
    s = norm(v)
    if "j1939" in s:
        return PROTO_J1939
    if "canopen" in s or s == "co":
        return PROTO_CANOPEN
    if s in ("can", "can20", "can20a", "can20b", "classic", "canfd", "fd", "raw", "std", "ext"):
        return PROTO_CAN
    raise ValueError(f"unknown protocol {v!r} (CAN / CANopen / J1939)")


def parse_send_type(v) -> Optional[str]:
    if _blank(v):
        return None
    s = norm(v)
    cyc = "cycl" in s or "period" in s or "주기" in s
    ev = any(x in s for x in ("event", "change", "spont", "write", "이벤트", "ondemand"))
    if cyc and ev:
        return SEND_CYCLIC_EVENT
    if cyc:
        return SEND_CYCLIC
    if ev:
        return SEND_EVENT
    raise ValueError(f"unknown send type {v!r} (Cyclic / Event / CyclicAndEvent)")


# ---------------------------------------------------------------------------
def _rows_from_file(path: str):
    """Yield (sheet_name, rows) for every sheet of an xlsx/xlsm or the CSV."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        with open(path, newline="", encoding="utf-8-sig") as f:
            sample = f.read(4096)
            f.seek(0)
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
            except csv.Error:
                dialect = csv.excel
            yield "csv", list(csv.reader(f, dialect))
        return
    if ext == ".xls":
        try:
            import pandas as pd
            for name, df in pd.read_excel(path, sheet_name=None, header=None, dtype=object).items():
                yield name, [[None if (isinstance(c, float) and c != c) else c for c in r]
                             for r in df.values.tolist()]
            return
        except Exception as e:  # pragma: no cover
            raise RuntimeError(f"{path}: .xls needs pandas+xlrd ({e}); save as .xlsx") from e
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    for ws in wb.worksheets:
        yield ws.title, [list(r) for r in ws.iter_rows(values_only=True)]
    wb.close()


def _find_header(rows, spec, need):
    for i, r in enumerate(rows[:15]):
        hm = map_header(r, spec)
        if all(k in hm for k in need) and len(hm) >= len(need) + 1:
            return i, hm
    return None, None


def load_table(path: str, ds: Dataset, bus_name: Optional[str] = None,
               id_hex: bool = True) -> None:
    fname = os.path.basename(path)
    default_bus = bus_name or os.path.splitext(fname)[0]
    sheets = list(_rows_from_file(path))
    found_msgs = False

    # --- buses first, so that message rows can reference them --------------
    for sname, rows in sheets:
        hi, hm = _find_header(rows, BUS_COLUMNS, ["bus", "bitrate"])
        if hi is None or "id" in map_header(rows[hi], COLUMNS):
            continue
        for rn, r in enumerate(rows[hi + 1:], start=hi + 2):
            get = lambda k: r[hm[k]] if k in hm and hm[k] < len(r) else None
            name = get("bus")
            if _blank(name) or str(name).startswith("#"):
                continue
            name = bus_name or str(name).strip()
            src = f"{fname}:{sname}:{rn}"
            try:
                b = ds.get_bus(name)
                br = parse_rate(get("bitrate"))
                if br:
                    b.bitrate, b.bitrate_source = br, src
                b.data_bitrate = parse_rate(get("data_bitrate")) or b.data_bitrate
                w, l = get("warn"), get("limit")
                b.warn_pct = float(w) if not _blank(w) else b.warn_pct
                b.limit_pct = float(l) if not _blank(l) else b.limit_pct
                if not _blank(get("description")):
                    b.description = str(get("description"))
            except (ValueError, TypeError) as e:
                ds.error(src, str(e))

    # --- messages ------------------------------------------------------------
    for sname, rows in sheets:
        hi, hm = _find_header(rows, COLUMNS, ["name"])
        if hi is None or not ({"id", "pgn", "co_object"} & hm.keys()):
            continue
        found_msgs = True
        n = 0
        for rn, r in enumerate(rows[hi + 1:], start=hi + 2):
            src = f"{fname}:{sname}:{rn}"
            get = lambda k: r[hm[k]] if k in hm and hm[k] < len(r) else None
            if all(_blank(c) for c in r):
                continue
            first = next((c for c in r if not _blank(c)), "")
            if str(first).strip().startswith("#"):
                continue
            try:
                if not parse_bool(get("enable"), True):
                    continue
                msg = _row_to_message(get, src, default_bus if _blank(get("bus")) or bus_name
                                      else str(get("bus")).strip(), id_hex,
                                      hm.get("payload") is not None and norm(rows[hi][hm["payload"]]) == "dlc")
                ds.messages.append(msg)
                n += 1
            except (ValueError, KeyError, TypeError) as e:
                ds.error(src, f"row skipped: {e}")
        ds.info(fname, f"sheet '{sname}': {n} messages")
    if not found_msgs:
        ds.error(fname, "no message table found (need columns 'Message Name' and 'CAN ID'/'PGN'/'CANopen Object')")


def _row_to_message(get, src, bus, id_hex, payload_is_dlc) -> Message:
    name = get("name")
    proto = parse_protocol(get("protocol"))
    co_obj_raw, pgn_raw = get("co_object"), get("pgn")
    if proto is None:
        proto = (PROTO_CANOPEN if not _blank(co_obj_raw) else
                 PROTO_J1939 if not _blank(pgn_raw) else PROTO_CAN)
    can_id = parse_int(get("id"), id_hex)
    fmt = norm(get("idformat"))
    extended = None
    if fmt:
        extended = fmt.startswith("ext") or fmt in ("29", "29bit", "1", "x")
    fd = parse_bool(get("fd"), False)
    payload = parse_int(get("payload"), False)
    info = ""

    if proto == PROTO_CANOPEN:
        obj = canopen_object_name(co_obj_raw) if not _blank(co_obj_raw) else None
        if not _blank(co_obj_raw) and obj is None:
            raise ValueError(f"unknown CANopen object {co_obj_raw!r} "
                             f"({', '.join(CANOPEN_OBJECTS)})")
        node = parse_int(get("node"), False)
        if can_id is None:
            if obj is None:
                raise ValueError("CANopen row needs 'CAN ID' or 'CANopen Object'")
            can_id = canopen_cob_id(obj, node)
        if payload is None and obj:
            payload = CANOPEN_OBJECTS[obj][2]
        extended = bool(extended) or can_id > 0x7FF
        info = "CANopen " + (f"{obj}" + (f" node {node}" if CANOPEN_OBJECTS[obj][1] else "")
                             if obj else canopen_decode(can_id))
        if name in (None, "") or _blank(name):
            name = info.replace("CANopen ", "").replace(" node ", "_N")
    elif proto == PROTO_J1939:
        prio = parse_int(get("prio"), False)
        pgn = parse_int(pgn_raw, True)
        sa = parse_int(get("sa"), True)
        da = parse_int(get("da"), True)
        if can_id is None:
            if pgn is None or sa is None:
                raise ValueError("J1939 row needs 'CAN ID' or 'PGN' + 'Source Address'")
            can_id = j1939_build_id(6 if prio is None else prio, pgn, sa, da)
        elif pgn is not None:
            p2, pgn2, sa2, _ = j1939_decode(can_id)
            if pgn2 != (pgn & (0x3FF00 if ((pgn >> 8) & 0xFF) < 240 else 0x3FFFF)) or \
                    (sa is not None and sa != sa2):
                raise ValueError(f"CAN ID 0x{can_id:08X} does not match PGN/SA columns")
        extended = True
        info = j1939_info(can_id)
    else:
        if can_id is None:
            raise ValueError("CAN row needs 'CAN ID'")
        if extended is None:
            extended = can_id > 0x7FF
        if not extended:
            co = canopen_decode(can_id)
            info = f"(as CANopen: {co})" if co else ""

    if _blank(name):
        name = f"MSG_{can_id:X}"
    lim = 0x1FFFFFFF if extended else 0x7FF
    if can_id > lim:
        raise ValueError(f"ID 0x{can_id:X} out of range for {'29' if extended else '11'}-bit")

    if payload is None:
        payload = 8
    if fd:
        if payload_is_dlc and 9 <= payload <= 15:
            payload = FD_DLC_TO_LEN[payload]
        if payload > 64:
            raise ValueError(f"CAN FD payload {payload} > 64")
        payload = fd_round_len(payload)
    elif payload > 8 and (proto != PROTO_J1939 or payload_is_dlc):
        payload = 8      # DLC 9..15 on classic CAN still means 8 bytes
    if proto == PROTO_J1939 and payload > 1785:
        raise ValueError("J1939 TP payload max is 1785 bytes")

    period = parse_ms(get("period"))
    mint = parse_ms(get("min_interval"))
    st = parse_send_type(get("send_type"))
    if st is None:
        st = SEND_CYCLIC if period else SEND_EVENT
    if st in (SEND_CYCLIC, SEND_CYCLIC_EVENT) and not period:
        raise ValueError(f"send type {st} needs 'Period (ms)'")
    bits = parse_int(get("frame_bits"), False)
    return Message(
        bus=bus, name=str(name).strip(), can_id=can_id, extended=extended, protocol=proto,
        payload=payload, period_ms=period, send_type=st, min_interval_ms=mint,
        jitter_ms=parse_ms(get("jitter")) or 0.0, deadline_ms=parse_ms(get("deadline")),
        fd=fd, brs=fd and parse_bool(get("brs"), True),
        transmitter="" if _blank(get("transmitter")) else str(get("transmitter")).strip(),
        frame_bits_override=bits or None,
        comment="" if _blank(get("comment")) else str(get("comment")),
        source=src, info=info)
