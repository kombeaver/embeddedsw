"""CANopen (CiA 301 predefined connection set) and SAE J1939 helpers."""
from __future__ import annotations

import math
import re
from typing import List, Optional, Tuple

from .model import Dataset, Message, PROTO_CANOPEN, PROTO_J1939

# ---------------------------------------------------------------------------
# CANopen
# ---------------------------------------------------------------------------
# object -> (base COB-ID, add node-id?, default payload bytes)
CANOPEN_OBJECTS = {
    "NMT":       (0x000, False, 2),
    "SYNC":      (0x080, False, 0),
    "EMCY":      (0x080, True, 8),
    "TIME":      (0x100, False, 6),
    "TPDO1":     (0x180, True, 8),
    "RPDO1":     (0x200, True, 8),
    "TPDO2":     (0x280, True, 8),
    "RPDO2":     (0x300, True, 8),
    "TPDO3":     (0x380, True, 8),
    "RPDO3":     (0x400, True, 8),
    "TPDO4":     (0x480, True, 8),
    "RPDO4":     (0x500, True, 8),
    "TSDO":      (0x580, True, 8),   # SDO server -> client (response)
    "RSDO":      (0x600, True, 8),   # SDO client -> server (request)
    "HEARTBEAT": (0x700, True, 1),
    "LSS_SLAVE": (0x7E4, False, 8),
    "LSS_MASTER": (0x7E5, False, 8),
}
CANOPEN_ALIASES = {
    "NMTEC": "HEARTBEAT", "NMT_EC": "HEARTBEAT", "HB": "HEARTBEAT",
    "NODEGUARD": "HEARTBEAT", "NODEGUARDING": "HEARTBEAT",
    "SDOTX": "TSDO", "SDO_TX": "TSDO", "SDORESP": "TSDO", "SDORESPONSE": "TSDO",
    "SDORX": "RSDO", "SDO_RX": "RSDO", "SDOREQ": "RSDO", "SDOREQUEST": "RSDO",
    "EMERGENCY": "EMCY", "TIMESTAMP": "TIME",
    "LSS": "LSS_MASTER",
}


def canopen_object_name(text: str) -> Optional[str]:
    key = re.sub(r"[\s\-]", "", str(text)).upper()
    if key in CANOPEN_OBJECTS:
        return key
    key2 = key.replace("_", "")
    for k in CANOPEN_OBJECTS:
        if k.replace("_", "") == key2:
            return k
    return CANOPEN_ALIASES.get(key) or CANOPEN_ALIASES.get(key2)


def canopen_cob_id(obj: str, node: Optional[int]) -> int:
    base, with_node, _ = CANOPEN_OBJECTS[obj]
    if with_node:
        if node is None or not 1 <= node <= 127:
            raise ValueError(f"{obj} needs a Node ID 1..127")
        return base + node
    return base


def canopen_decode(cob_id: int) -> str:
    """Best-effort description of an 11-bit ID in the predefined connection set."""
    if cob_id == 0x000:
        return "NMT"
    if cob_id == 0x080:
        return "SYNC"
    if cob_id == 0x100:
        return "TIME"
    if cob_id in (0x7E4, 0x7E5):
        return "LSS"
    fc, node = cob_id & 0x780, cob_id & 0x07F
    if node == 0:
        return ""
    for name, (base, with_node, _) in CANOPEN_OBJECTS.items():
        if with_node and base == fc:
            return f"{name} node {node}"
    return ""


# ---------------------------------------------------------------------------
# J1939
# ---------------------------------------------------------------------------
PGN_TP_CM = 0xEC00
PGN_TP_DT = 0xEB00
TP_CM_PRIORITY = 7
BAM_MIN_DT_GAP_MS = 50


def j1939_build_id(priority: int, pgn: int, sa: int, da: Optional[int] = None) -> int:
    if not 0 <= priority <= 7:
        raise ValueError("J1939 priority must be 0..7")
    pgn &= 0x3FFFF
    pf = (pgn >> 8) & 0xFF
    if pf < 240:                       # PDU1: PS = destination address
        pgn = (pgn & 0x3FF00) | ((0xFF if da is None else da) & 0xFF)
    return (priority << 26) | (pgn << 8) | (sa & 0xFF)


def j1939_decode(can_id: int) -> Tuple[int, int, int, Optional[int]]:
    """Return (priority, PGN, SA, DA-or-None)."""
    prio = (can_id >> 26) & 0x7
    pgn = (can_id >> 8) & 0x3FFFF
    sa = can_id & 0xFF
    pf, ps = (pgn >> 8) & 0xFF, pgn & 0xFF
    if pf < 240:
        return prio, pgn & 0x3FF00, sa, ps
    return prio, pgn, sa, None


def j1939_info(can_id: int) -> str:
    prio, pgn, sa, da = j1939_decode(can_id)
    s = f"P{prio} PGN 0x{pgn:04X} ({pgn}) SA 0x{sa:02X}"
    if da is not None:
        s += f" DA 0x{da:02X}"
    return s


def expand_j1939_tp(msg: Message, ds: Dataset) -> List[Message]:
    """Replace a classic-CAN J1939 PG > 8 bytes by its transport-protocol frames.

    BAM (DA = 0xFF):   TP.CM_BAM + N x TP.DT
    RTS/CTS (DA set):  TP.CM_RTS + TP.CM_CTS + N x TP.DT + TP.CM_EndOfMsgAck
    All frames are 8 bytes, priority 7, and repeat with the parent's period.
    """
    _, _, sa, da = j1939_decode(msg.can_id)
    if da is None:
        da = 0xFF
    n_dt = math.ceil(msg.payload / 7)
    period = msg.rate_period_ms
    common = dict(bus=msg.bus, extended=True, protocol=PROTO_J1939, payload=8,
                  period_ms=msg.period_ms, send_type=msg.send_type,
                  min_interval_ms=msg.min_interval_ms, jitter_ms=msg.jitter_ms,
                  deadline_ms=msg.deadline_ms, source=msg.source,
                  derived_from=msg.name, comment=msg.comment)

    def mk(suffix, pgn, src, dst, tx):
        cid = j1939_build_id(TP_CM_PRIORITY, pgn, src, dst)
        return Message(name=f"{msg.name}.{suffix}", can_id=cid, transmitter=tx,
                       info=f"J1939 TP for {msg.name} ({msg.payload} B) | " + j1939_info(cid),
                       **common)

    out = []
    if da == 0xFF:
        out.append(mk("TP.CM_BAM", PGN_TP_CM, sa, 0xFF, msg.transmitter))
        out += [mk(f"TP.DT{i + 1}", PGN_TP_DT, sa, 0xFF, msg.transmitter) for i in range(n_dt)]
        if period and period < n_dt * BAM_MIN_DT_GAP_MS:
            ds.warn(msg.source, f"{msg.name}: BAM with {n_dt} packets needs >= "
                    f"{n_dt * BAM_MIN_DT_GAP_MS} ms (50 ms DT spacing) but period is {period} ms")
    else:
        rx = f"0x{da:02X}"
        out.append(mk("TP.CM_RTS", PGN_TP_CM, sa, da, msg.transmitter))
        out.append(mk("TP.CM_CTS", PGN_TP_CM, da, sa, rx))
        out += [mk(f"TP.DT{i + 1}", PGN_TP_DT, sa, da, msg.transmitter) for i in range(n_dt)]
        out.append(mk("TP.CM_EOMA", PGN_TP_CM, da, sa, rx))
    ds.info(msg.source, f"{msg.name}: {msg.payload} B J1939 PG expanded to {len(out)} TP frames")
    return out
