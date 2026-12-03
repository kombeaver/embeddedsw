"""Data model shared by all input readers, the analysis and the report."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

PROTO_CAN = "CAN"
PROTO_CANOPEN = "CANopen"
PROTO_J1939 = "J1939"
PROTOCOLS = (PROTO_CAN, PROTO_CANOPEN, PROTO_J1939)

SEND_CYCLIC = "Cyclic"
SEND_EVENT = "Event"
SEND_CYCLIC_EVENT = "CyclicAndEvent"
SEND_TYPES = (SEND_CYCLIC, SEND_EVENT, SEND_CYCLIC_EVENT)

DEFAULT_BITRATE = 500_000


@dataclass
class Bus:
    name: str
    bitrate: Optional[float] = None        # nominal (arbitration) bit/s
    data_bitrate: Optional[float] = None   # CAN FD data-phase bit/s
    warn_pct: Optional[float] = None
    limit_pct: Optional[float] = None
    description: str = ""
    bitrate_source: str = ""


@dataclass
class Message:
    bus: str
    name: str
    can_id: int
    extended: bool
    protocol: str = PROTO_CAN
    payload: int = 8                       # data bytes on the wire
    period_ms: Optional[float] = None      # cycle time
    send_type: str = SEND_CYCLIC
    min_interval_ms: Optional[float] = None  # minimum gap for event frames
    jitter_ms: float = 0.0
    deadline_ms: Optional[float] = None
    fd: bool = False
    brs: bool = False
    transmitter: str = ""
    frame_bits_override: Optional[int] = None
    comment: str = ""
    source: str = ""                       # file[:sheet:row]
    info: str = ""                         # decoded protocol info
    derived_from: str = ""                 # J1939 TP: parent message name

    # ------------------------------------------------------------------
    @property
    def id_hex(self) -> str:
        return f"0x{self.can_id:08X}" if self.extended else f"0x{self.can_id:03X}"

    @property
    def rate_period_ms(self) -> Optional[float]:
        """Period used for load / timing: the worst-case (shortest) inter-arrival."""
        cands = []
        if self.send_type in (SEND_CYCLIC, SEND_CYCLIC_EVENT) and self.period_ms:
            cands.append(self.period_ms)
        if self.send_type in (SEND_EVENT, SEND_CYCLIC_EVENT) and self.min_interval_ms:
            cands.append(self.min_interval_ms)
        return min(cands) if cands else None

    @property
    def effective_deadline_ms(self) -> Optional[float]:
        return self.deadline_ms if self.deadline_ms else self.rate_period_ms

    def priority_key(self):
        """Arbitration order (smaller wins). Works for mixed 11/29-bit IDs.

        The 11 base-ID bits are compared first; with equal base IDs the
        standard frame wins (its RTR/RRS bit is dominant where the extended
        frame sends a recessive SRR bit), then the 18 extension bits decide.
        """
        if self.extended:
            return (self.can_id >> 18, 1, self.can_id & 0x3FFFF)
        return (self.can_id, 0, 0)


@dataclass
class Issue:
    level: str          # INFO / WARN / ERROR
    source: str
    text: str


@dataclass
class Dataset:
    buses: dict = field(default_factory=dict)       # name -> Bus
    messages: List[Message] = field(default_factory=list)
    issues: List[Issue] = field(default_factory=list)
    inputs: List[str] = field(default_factory=list)

    def warn(self, source, text):
        self.issues.append(Issue("WARN", source, text))

    def error(self, source, text):
        self.issues.append(Issue("ERROR", source, text))

    def info(self, source, text):
        self.issues.append(Issue("INFO", source, text))

    def get_bus(self, name: str) -> Bus:
        if name not in self.buses:
            self.buses[name] = Bus(name)
        return self.buses[name]
