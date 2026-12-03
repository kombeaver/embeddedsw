"""Bus-load and worst-case response-time analysis.

Bus load (per bus):
    U = sum_i C_i / T_i
    C_i  transmission time of frame i (bit count / bit rate, CAN FD data phase
         at the data bit rate), T_i period (or minimum interval of event frames)

Worst-case response time (Davis et al. 2007, revised CAN schedulability
analysis, non-preemptive fixed priority, priority = arbitration ID):

    B_m   = max C_k over lower-priority frames k  (blocking)
    t_m   = B_m + sum_{k in hep(m)} ceil((t_m + J_k) / T_k) * C_k   (busy period)
    Q_m   = ceil((t_m + J_m) / T_m)
    w_m(q)= B_m + q*C_m + sum_{k in hp(m)} ceil((w_m(q) + J_k + tau_bit) / T_k) * C_k
    R_m   = max_{q < Q_m} ( J_m + w_m(q) - q*T_m + C_m )

All arithmetic is done in integer nanoseconds.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .frame import ceil_div, frame_timing, to_ns
from .model import DEFAULT_BITRATE, Bus, Dataset, Message, PROTO_J1939
from .protocols import expand_j1939_tp

INF = float("inf")
MAX_Q = 20000
HORIZON_NS = 60 * 10**9      # give up when a busy period exceeds 60 s


@dataclass
class MsgResult:
    msg: Message
    rank: int = 0                        # 1 = highest priority on its bus
    bits_min: float = 0.0                # equivalent nominal bits, no stuffing
    bits_max: float = 0.0                # equivalent nominal bits, worst-case stuffing
    c_min_us: float = 0.0
    c_max_us: float = 0.0
    load_min_pct: float = 0.0
    load_max_pct: float = 0.0
    blocking_us: float = 0.0
    wcrt_ms: Optional[float] = None      # None = not analysed, inf = unbounded
    deadline_ms: Optional[float] = None
    status: str = ""                     # OK / MISS / UNBOUNDED / NO-RATE

    @property
    def slack_ms(self):
        if self.wcrt_ms is None or self.deadline_ms is None or self.wcrt_ms == INF:
            return None
        return self.deadline_ms - self.wcrt_ms


@dataclass
class BusResult:
    bus: Bus
    messages: List[MsgResult] = field(default_factory=list)
    load_min_pct: float = 0.0
    load_max_pct: float = 0.0
    n_cyclic: int = 0
    n_event_unbounded: int = 0
    by_protocol: Dict[str, float] = field(default_factory=dict)   # worst-case %
    by_tx: Dict[str, float] = field(default_factory=dict)
    misses: int = 0
    status: str = ""
    max_wcrt_ms: float = 0.0
    frames_per_s: float = 0.0


@dataclass
class Options:
    default_bitrate: float = DEFAULT_BITRATE
    default_data_bitrate: Optional[float] = None
    bitrate_override: Dict[str, float] = field(default_factory=dict)
    data_bitrate_override: Dict[str, float] = field(default_factory=dict)
    warn_pct: float = 50.0
    limit_pct: float = 70.0
    expand_tp: bool = True
    dedupe: bool = True


# ---------------------------------------------------------------------------
def prepare(ds: Dataset, opt: Options) -> None:
    """Resolve bit rates, expand J1939 TP, check for duplicate IDs."""
    for name in {m.bus for m in ds.messages}:
        ds.get_bus(name)
    for b in ds.buses.values():
        if b.name in opt.bitrate_override:
            b.bitrate, b.bitrate_source = opt.bitrate_override[b.name], "command line"
        elif "*" in opt.bitrate_override:
            b.bitrate, b.bitrate_source = opt.bitrate_override["*"], "command line"
        if not b.bitrate:
            b.bitrate, b.bitrate_source = opt.default_bitrate, "default"
            if any(m.bus == b.name for m in ds.messages):
                ds.warn(b.name, f"bit rate unknown - using default {opt.default_bitrate / 1000:g} kbit/s")
        if b.name in opt.data_bitrate_override:
            b.data_bitrate = opt.data_bitrate_override[b.name]
        elif "*" in opt.data_bitrate_override:
            b.data_bitrate = opt.data_bitrate_override["*"]
        b.data_bitrate = b.data_bitrate or opt.default_data_bitrate
        b.warn_pct = b.warn_pct if b.warn_pct is not None else opt.warn_pct
        b.limit_pct = b.limit_pct if b.limit_pct is not None else opt.limit_pct

    out: List[Message] = []
    for m in ds.messages:
        if m.protocol == PROTO_J1939 and not m.fd and m.payload > 8:
            if opt.expand_tp:
                out += expand_j1939_tp(m, ds)
                continue
            ds.warn(m.source, f"{m.name}: {m.payload} B > 8 counted as one 8-byte frame (--no-tp)")
            m.payload = 8
        if m.fd and m.brs and not ds.buses[m.bus].data_bitrate:
            ds.warn(m.source, f"{m.name}: CAN FD with BRS but no data bit rate for bus "
                    f"'{m.bus}' - data phase computed at nominal rate")
        if m.rate_period_ms is None:
            ds.warn(m.source, f"{m.name}: event frame without minimum interval - "
                    "not counted in bus load (only as blocking in timing analysis)")
        out.append(m)

    # duplicate identifiers on one bus
    seen: Dict[tuple, Message] = {}
    final: List[Message] = []
    for m in out:
        key = (m.bus, m.can_id, m.extended)
        prev = seen.get(key)
        if prev is None or m.derived_from:
            seen.setdefault(key, m)
            final.append(m)
            continue
        same = (prev.payload == m.payload and prev.rate_period_ms == m.rate_period_ms
                and prev.fd == m.fd)
        if same and opt.dedupe:
            ds.warn(m.source, f"{m.name} {m.id_hex} duplicates {prev.name} ({prev.source}) "
                    "- identical definition counted once")
            continue
        ds.error(m.source, f"ID collision on bus '{m.bus}': {m.name} {m.id_hex} also used by "
                 f"{prev.name} ({prev.source}) - both counted")
        final.append(m)
    ds.messages = final


# ---------------------------------------------------------------------------
def analyse(ds: Dataset) -> List[BusResult]:
    per_bus: Dict[str, List[Message]] = defaultdict(list)
    for m in ds.messages:
        per_bus[m.bus].append(m)
    results = []
    for bname in sorted(per_bus, key=lambda n: list(ds.buses).index(n)):
        results.append(_analyse_bus(ds.buses[bname], per_bus[bname]))
    return results


def _analyse_bus(bus: Bus, msgs: List[Message]) -> BusResult:
    br = BusResult(bus)
    order = sorted(msgs, key=lambda m: m.priority_key())
    for rank, m in enumerate(order, 1):
        tmin = frame_timing(m.payload, m.extended, m.fd, m.brs, bus.bitrate, bus.data_bitrate,
                            stuffing=False, bits_override=m.frame_bits_override)
        tmax = frame_timing(m.payload, m.extended, m.fd, m.brs, bus.bitrate, bus.data_bitrate,
                            stuffing=True, bits_override=m.frame_bits_override)
        r = MsgResult(m, rank, tmin.equiv_bits, tmax.equiv_bits,
                      tmin.time_s * 1e6, tmax.time_s * 1e6)
        T = m.rate_period_ms
        if T:
            r.load_min_pct = tmin.time_s / (T / 1000) * 100
            r.load_max_pct = tmax.time_s / (T / 1000) * 100
            br.n_cyclic += 1
            br.frames_per_s += 1000.0 / T
        else:
            br.n_event_unbounded += 1
        r.deadline_ms = m.effective_deadline_ms
        br.messages.append(r)

    br.load_min_pct = sum(r.load_min_pct for r in br.messages)
    br.load_max_pct = sum(r.load_max_pct for r in br.messages)
    for r in br.messages:
        br.by_protocol[r.msg.protocol] = br.by_protocol.get(r.msg.protocol, 0) + r.load_max_pct
        tx = r.msg.transmitter or "(unknown)"
        br.by_tx[tx] = br.by_tx.get(tx, 0) + r.load_max_pct

    _response_times(bus, br.messages)
    br.misses = sum(1 for r in br.messages if r.status in ("MISS", "UNBOUNDED"))
    finite = [r.wcrt_ms for r in br.messages if r.wcrt_ms not in (None, INF)]
    br.max_wcrt_ms = max(finite) if finite else 0.0
    if br.load_max_pct >= bus.limit_pct or br.misses:
        br.status = "NG"
    elif br.load_max_pct >= bus.warn_pct:
        br.status = "WARN"
    else:
        br.status = "OK"
    return br


def _response_times(bus: Bus, rs: List[MsgResult]) -> None:
    tau = to_ns(1.0 / bus.bitrate)
    C = [to_ns(r.c_max_us / 1e6) for r in rs]
    T = [to_ns(r.msg.rate_period_ms / 1000) if r.msg.rate_period_ms else None for r in rs]
    J = [to_ns(r.msg.jitter_ms / 1000) for r in rs]
    n = len(rs)
    # suffix max of C for blocking
    lp_max = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        lp_max[i] = max(C[i], lp_max[i + 1])

    for i, r in enumerate(rs):
        B = lp_max[i + 1]
        r.blocking_us = B / 1000
        hp = [k for k in range(i) if T[k]]
        hp_util = sum(C[k] / T[k] for k in hp)
        if hp_util + (C[i] / T[i] if T[i] else 0) >= 1.0:
            r.wcrt_ms, r.status = INF, "UNBOUNDED"
            continue
        # busy period
        t = B + C[i]
        while True:
            nt = B + sum(ceil_div(t + J[k], T[k]) * C[k] for k in hp)
            nt += ceil_div(t + J[i], T[i]) * C[i] if T[i] else C[i]
            if nt == t or nt > HORIZON_NS:
                break
            t = nt
        if t > HORIZON_NS:
            r.wcrt_ms, r.status = INF, "UNBOUNDED"
            continue
        Q = min(ceil_div(t + J[i], T[i]), MAX_Q) if T[i] else 1
        R = 0
        w = B
        for q in range(Q):
            w = max(w, B + q * C[i])
            while True:
                nw = B + q * C[i] + sum(ceil_div(w + J[k] + tau, T[k]) * C[k] for k in hp)
                if nw == w or nw > HORIZON_NS:
                    break
                w = nw
            if w > HORIZON_NS:
                R = None
                break
            R = max(R, J[i] + w - (q * T[i] if T[i] else 0) + C[i])
        if R is None:
            r.wcrt_ms, r.status = INF, "UNBOUNDED"
            continue
        r.wcrt_ms = R / 1e6
        if r.deadline_ms is None:
            r.status = "NO-RATE"
        else:
            r.status = "OK" if r.wcrt_ms <= r.deadline_ms + 1e-9 else "MISS"
