"""On-wire frame length / transmission time of Classical CAN and CAN FD frames.

Classical CAN (Davis, Burns, Bril, Lukkien 2007, "Controller Area Network
(CAN) schedulability analysis: Refuted, revisited and revised"):

    bits = g + 8n + 13 + floor((g + 8n - 1) / 4)

    g = 34 (11-bit ID) or 54 (29-bit ID): bits exposed to bit stuffing
    13 = CRC delimiter, ACK slot, ACK delimiter, EOF (7) and IFS (3)
    floor(...) = worst-case number of stuff bits

    -> 11-bit/8 byte: 111 bits (no stuffing) .. 135 bits (worst case)
    -> 29-bit/8 byte: 131 bits (no stuffing) .. 160 bits (worst case)

CAN FD (ISO 11898-1:2015): the arbitration phase and the frame tail run at
the nominal bit rate, the data phase (ESI, DLC, data, stuff count, CRC) runs
at the data bit rate when BRS is set.  Dynamic stuff bits are inserted up to
the end of the data field; the CRC field uses fixed stuff bits.  The worst-case
dynamic stuff bits are split conservatively, as many as possible being
charged to the (slower) arbitration phase.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

FD_SIZES = (0, 1, 2, 3, 4, 5, 6, 7, 8, 12, 16, 20, 24, 32, 48, 64)
FD_DLC_TO_LEN = {9: 12, 10: 16, 11: 20, 12: 24, 13: 32, 14: 48, 15: 64}


def fd_round_len(n: int) -> int:
    """Round a payload length up to the next valid CAN FD data length."""
    for s in FD_SIZES:
        if n <= s:
            return s
    return 64


@dataclass
class FrameTiming:
    bits_nominal: int        # bits at the nominal bit rate
    bits_data: int           # bits at the data bit rate (CAN FD + BRS)
    time_s: float            # transmission time incl. interframe space
    equiv_bits: float        # time expressed in nominal bit times


def classic_bits(payload: int, extended: bool, stuffing: bool = True) -> int:
    n = max(0, min(payload, 8))
    g = 54 if extended else 34
    bits = g + 8 * n + 13
    if stuffing:
        bits += (g + 8 * n - 1) // 4
    return bits


def fd_bits(payload: int, extended: bool, stuffing: bool = True):
    """Return (bits_in_arbitration_and_tail, bits_in_data_phase)."""
    n = fd_round_len(max(0, payload))
    # SOF..BRS: std 1+11+RRS+IDE+FDF+res+BRS = 17; ext adds SRR + 18 ID bits
    arb = 36 if extended else 17
    data_dyn = 1 + 4 + 8 * n               # ESI + DLC + data
    tail = 13                              # CRC delim, ACK, ACK delim, EOF, IFS
    # stuff count (4) + CRC (17|21) + fixed stuff bits (6|7)
    crc_field = 27 if n <= 16 else 32
    arb_stuff = data_stuff = 0
    if stuffing:
        total = (arb + data_dyn - 1) // 4
        arb_stuff = (arb - 1) // 4
        data_stuff = total - arb_stuff
    return arb + arb_stuff + tail, data_dyn + data_stuff + crc_field


def frame_timing(payload: int, extended: bool, fd: bool, brs: bool,
                 bitrate: float, data_bitrate: float | None,
                 stuffing: bool = True,
                 bits_override: int | None = None) -> FrameTiming:
    if bits_override:
        t = bits_override / bitrate
        return FrameTiming(bits_override, 0, t, float(bits_override))
    if not fd:
        b = classic_bits(payload, extended, stuffing)
        return FrameTiming(b, 0, b / bitrate, float(b))
    nom, dat = fd_bits(payload, extended, stuffing)
    drate = data_bitrate if (brs and data_bitrate) else bitrate
    t = nom / bitrate + dat / drate
    return FrameTiming(nom, dat, t, t * bitrate)


def ceil_div(a: int, b: int) -> int:
    return -(-a // b)


def to_ns(seconds: float) -> int:
    return int(math.ceil(seconds * 1e9 - 1e-6))
