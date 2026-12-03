"""Minimal, dependency-free DBC (CANdb++) reader for bus-load purposes.

Reads messages (BO_) and the attributes relevant for timing:
  GenMsgCycleTime / CycleTime            -> period
  GenMsgSendType                         -> cyclic / event
  GenMsgDelayTime / GenMsgMinInterval    -> minimum interval of event frames
  VFrameFormat                           -> J1939PG, *_FD
  CANFD_BRS                              -> bit-rate switch
  Baudrate / BaudrateCANFD (network)     -> bit rates
  ProtocolType (network) J1939 / CANopen -> protocol label
"""
from __future__ import annotations

import os
import re
from typing import Dict, List

from .frame import fd_round_len
from .model import (Dataset, Message, PROTO_CAN, PROTO_CANOPEN, PROTO_J1939,
                    SEND_CYCLIC, SEND_CYCLIC_EVENT, SEND_EVENT)
from .protocols import canopen_decode, j1939_info

_TOKEN = re.compile(r'"(?:[^"\\]|\\.)*"|[^\s;:,]+')
_BO = re.compile(r"^BO_\s+(\d+)\s+(\w+)\s*:\s*(\d+)\s+(\S+)")
_MULTI_LINE_KW = ("CM_", "BA_DEF_", "BA_DEF_DEF_", "BA_", "VAL_", "BA_DEF_REL_",
                  "BA_REL_", "BA_DEF_DEF_REL_", "SIG_VALTYPE_", "SG_MUL_VAL_",
                  "VAL_TABLE_", "BO_TX_BU_", "SIG_GROUP_", "EV_", "ENVVAR_DATA_")

CYCLE_ATTRS = ("GenMsgCycleTime", "CycleTime", "GenMsgCycleTimeActive", "MsgCycleTime")
MININT_ATTRS = ("GenMsgDelayTime", "GenMsgMinInterval", "GenMsgMinDelayTime", "MinInterval")
DEADLINE_ATTRS = ("GenMsgDeadline", "Deadline")


def _read_text(path: str) -> str:
    raw = open(path, "rb").read()
    for enc in ("utf-8-sig", "cp1252", "cp949", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("latin-1", errors="replace")


def _statements(text: str):
    """Yield logical statements; keyword statements ending in ';' may wrap lines."""
    buf = None
    for line in text.splitlines():
        s = line.strip()
        if buf is not None:
            buf += " " + s
            if _complete(buf):
                yield buf
                buf = None
            continue
        if not s:
            continue
        parts = s.split(None, 1)
        # a bare keyword is a line of the NS_ (new symbols) list, not a statement
        if parts[0] in _MULTI_LINE_KW and len(parts) > 1 and not _complete(s):
            buf = s
            continue
        yield s
    if buf:
        yield buf


def _complete(s: str) -> bool:
    quotes = len(re.findall(r'(?<!\\)"', s))
    return quotes % 2 == 0 and s.rstrip().endswith(";")


def _unq(tok: str) -> str:
    return tok[1:-1] if tok.startswith('"') and tok.endswith('"') else tok


def _num(tok: str):
    try:
        f = float(tok)
        return int(f) if f.is_integer() else f
    except ValueError:
        return _unq(tok)


def parse_dbc(path: str) -> dict:
    """Return {'messages': [...], 'net': {...attr}, 'msg_attr': {id: {...}}, 'defaults': {...}}."""
    text = _read_text(path)
    msgs: List[dict] = []
    enums: Dict[str, List[str]] = {}
    defaults: Dict[str, object] = {}
    net: Dict[str, object] = {}
    msg_attr: Dict[int, Dict[str, object]] = {}

    for st in _statements(text):
        if st.startswith("BO_ "):
            m = _BO.match(st)
            if m:
                msgs.append(dict(raw_id=int(m.group(1)), name=m.group(2),
                                 dlc=int(m.group(3)), tx=m.group(4)))
        elif st.startswith("BA_DEF_DEF_ "):
            toks = _TOKEN.findall(st[len("BA_DEF_DEF_"):])
            if len(toks) >= 2:
                defaults[_unq(toks[0])] = _num(toks[1])
        elif st.startswith("BA_DEF_ "):
            toks = _TOKEN.findall(st[len("BA_DEF_"):])
            if toks and toks[0] in ("BU_", "BO_", "SG_", "EV_"):
                toks = toks[1:]
            if len(toks) >= 2 and toks[1] == "ENUM":
                enums[_unq(toks[0])] = [_unq(t) for t in toks[2:]]
        elif st.startswith("BA_ "):
            toks = _TOKEN.findall(st[len("BA_"):])
            if not toks:
                continue
            name = _unq(toks[0])
            rest = toks[1:]
            if not rest:
                continue
            if rest[0] == "BO_" and len(rest) >= 3:
                msg_attr.setdefault(int(rest[1]), {})[name] = _num(rest[2])
            elif rest[0] in ("BU_", "SG_", "EV_"):
                continue
            else:
                net[name] = _num(rest[0])

    def resolve(name, value):
        if name in enums and isinstance(value, int) and 0 <= value < len(enums[name]):
            return enums[name][value]
        return value

    # resolve enums (defaults of enum attributes are given as strings)
    net = {k: resolve(k, v) for k, v in net.items()}
    msg_attr = {i: {k: resolve(k, v) for k, v in a.items()} for i, a in msg_attr.items()}
    return dict(messages=msgs, net=net, msg_attr=msg_attr, defaults=defaults, enums=enums)


def _attr(attrs: dict, defaults: dict, names):
    for n in names:
        if n in attrs:
            return attrs[n]
    for n in names:
        if n in defaults:
            return defaults[n]
    return None


def _send_type(value) -> str:
    v = str(value or "").lower().replace(" ", "")
    if not v:
        return ""
    if "cyclic" in v and any(x in v for x in ("change", "write", "spontan", "event", "ifactive")):
        return SEND_CYCLIC_EVENT
    if "cyclic" in v or "periodic" in v:
        return SEND_CYCLIC
    return SEND_EVENT


def _bitrates(net: dict):
    nominal = data = None
    for k, v in net.items():
        kl = k.lower()
        if not any(x in kl for x in ("baud", "bitrate", "bit_rate")):
            continue
        if not isinstance(v, (int, float)) or v <= 0:
            continue
        val = float(v) * (1000 if v < 10000 else 1)   # kbit/s values are common
        if "fd" in kl or "data" in kl:
            data = val
        else:
            nominal = val
    return nominal, data


def load_dbc(path: str, ds: Dataset, bus_name: str | None = None) -> None:
    db = parse_dbc(path)
    net, defaults = db["net"], db["defaults"]
    bus_name = bus_name or os.path.splitext(os.path.basename(path))[0]
    bus = ds.get_bus(bus_name)
    nominal, data = _bitrates(net)
    if nominal and not bus.bitrate:
        bus.bitrate, bus.bitrate_source = nominal, os.path.basename(path)
    if data and not bus.data_bitrate:
        bus.data_bitrate = data
    proto_type = str(net.get("ProtocolType", defaults.get("ProtocolType", ""))).lower()
    bus_type = str(net.get("BusType", defaults.get("BusType", ""))).lower()

    count = 0
    for m in db["messages"]:
        raw_id, name = m["raw_id"], m["name"]
        if name == "VECTOR__INDEPENDENT_SIG_MSG":
            continue
        src = f"{os.path.basename(path)}:{name}"
        attrs = db["msg_attr"].get(raw_id, {})
        extended = bool(raw_id & 0x80000000)
        can_id = raw_id & 0x1FFFFFFF
        if not extended and can_id > 0x7FF:
            extended = True
        fmt = str(_attr(attrs, defaults, ("VFrameFormat",)) or "")
        fd = "fd" in fmt.lower()
        brs_attr = _attr(attrs, defaults, ("CANFD_BRS", "GenMsgCANFD_BRS"))
        brs = fd and (str(brs_attr) in ("1", "True", "true", "Yes") if brs_attr is not None else True)

        if "j1939" in fmt.lower() or (extended and "j1939" in proto_type):
            proto = PROTO_J1939
        elif "canopen" in proto_type and not extended:
            proto = PROTO_CANOPEN
        else:
            proto = PROTO_CAN

        payload = m["dlc"]
        if fd:
            payload = fd_round_len(payload)
        elif payload > 8 and proto != PROTO_J1939:
            ds.warn(src, f"DLC {payload} > 8 on a classical CAN frame - treated as 8 bytes")
            payload = 8

        cyc = _attr(attrs, defaults, CYCLE_ATTRS)
        cyc = float(cyc) if isinstance(cyc, (int, float)) and cyc > 0 else None
        mint = _attr(attrs, defaults, MININT_ATTRS)
        mint = float(mint) if isinstance(mint, (int, float)) and mint > 0 else None
        dl = _attr(attrs, defaults, DEADLINE_ATTRS)
        dl = float(dl) if isinstance(dl, (int, float)) and dl > 0 else None
        st = _send_type(_attr(attrs, defaults, ("GenMsgSendType", "SendType")))
        if not st or (st in (SEND_CYCLIC, SEND_CYCLIC_EVENT) and not cyc):
            st = SEND_CYCLIC if cyc else SEND_EVENT
        if st == SEND_EVENT and cyc and not mint:
            # non-cyclic send type but a cycle time is given: use it as rate
            st = SEND_CYCLIC

        if proto == PROTO_J1939:
            info = j1939_info(can_id)
        elif not extended:
            info = canopen_decode(can_id)
            info = f"CANopen {info}" if info and proto == PROTO_CANOPEN else (
                f"(as CANopen: {info})" if info else "")
        else:
            info = ""
        if "fd" in bus_type and not fd:
            info = (info + " | classic frame on CAN FD bus").strip(" |")

        ds.messages.append(Message(
            bus=bus_name, name=name, can_id=can_id, extended=extended, protocol=proto,
            payload=payload, period_ms=cyc, send_type=st, min_interval_ms=mint,
            deadline_ms=dl, fd=fd, brs=brs, transmitter="" if m["tx"] == "Vector__XXX" else m["tx"],
            source=src, info=info))
        count += 1
    ds.info(os.path.basename(path), f"DBC: {count} messages -> bus '{bus_name}'"
            + (f", bitrate {nominal:.0f} bit/s from DBC" if nominal else ""))
