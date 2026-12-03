import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from canbusload.analysis import Options, analyse, prepare  # noqa: E402
from canbusload.cli import main  # noqa: E402
from canbusload.dbc import load_dbc  # noqa: E402
from canbusload.frame import classic_bits, fd_bits, fd_round_len, frame_timing  # noqa: E402
from canbusload.model import Bus, Dataset, Message  # noqa: E402
from canbusload.protocols import (canopen_cob_id, j1939_build_id,  # noqa: E402
                                  j1939_decode)
from canbusload.table_io import load_table, parse_int, parse_rate  # noqa: E402
from canbusload.template import write_template  # noqa: E402

EX = os.path.join(ROOT, "examples")


def run(ds, **kw):
    prepare(ds, Options(**kw))
    return {r.bus.name: r for r in analyse(ds)}


class FrameBits(unittest.TestCase):
    def test_classic(self):
        self.assertEqual(classic_bits(8, False, False), 111)
        self.assertEqual(classic_bits(8, False, True), 135)
        self.assertEqual(classic_bits(8, True, False), 131)
        self.assertEqual(classic_bits(8, True, True), 160)
        self.assertEqual(classic_bits(0, False, True), 55)

    def test_fd(self):
        self.assertEqual(fd_round_len(9), 12)
        self.assertEqual(fd_round_len(33), 48)
        nom, dat = fd_bits(64, False, stuffing=False)
        self.assertEqual((nom, dat), (30, 5 + 512 + 32))
        t = frame_timing(64, False, True, True, 500e3, 2e6, stuffing=False)
        self.assertAlmostEqual(t.time_s * 1e6, 60 + 274.5)
        # without BRS everything runs at the nominal rate
        t2 = frame_timing(64, False, True, False, 500e3, 2e6, stuffing=False)
        self.assertAlmostEqual(t2.time_s * 1e6, (30 + 549) * 2)


class Protocols(unittest.TestCase):
    def test_canopen(self):
        self.assertEqual(canopen_cob_id("TPDO1", 5), 0x185)
        self.assertEqual(canopen_cob_id("HEARTBEAT", 127), 0x77F)
        self.assertEqual(canopen_cob_id("SYNC", None), 0x080)
        with self.assertRaises(ValueError):
            canopen_cob_id("TPDO1", None)

    def test_j1939(self):
        self.assertEqual(j1939_build_id(3, 0xF004, 0x00), 0x0CF00400)
        self.assertEqual(j1939_build_id(6, 0xFEF1, 0x00), 0x18FEF100)
        self.assertEqual(j1939_build_id(3, 0x0000, 0x03, 0x00), 0x0C000003)   # PDU1
        self.assertEqual(j1939_decode(0x0C000003), (3, 0x0000, 0x03, 0x00))
        self.assertEqual(j1939_decode(0x18FEF100), (6, 0xFEF1, 0x00, None))

    def test_mixed_priority(self):
        std = Message("b", "s", 0x300, False)
        ext = Message("b", "e", 0x0C00FF00, True)     # base ID 0x300
        ext_hi = Message("b", "e2", 0x0BFFFFFF, True)  # base ID 0x2FF
        order = sorted([std, ext, ext_hi], key=Message.priority_key)
        self.assertEqual([m.name for m in order], ["e2", "s", "e"])


class Parsing(unittest.TestCase):
    def test_values(self):
        self.assertEqual(parse_int("100", True), 0x100)
        self.assertEqual(parse_int(100, True), 0x100)
        self.assertEqual(parse_int("d:256", True), 256)
        self.assertEqual(parse_int("18FEF100", False), 0x18FEF100)
        self.assertEqual(parse_rate("500k"), 500e3)
        self.assertEqual(parse_rate(250), 250e3)
        self.assertEqual(parse_rate("1M"), 1e6)

    def test_dbc(self):
        ds = Dataset()
        load_dbc(os.path.join(EX, "j1939_powertrain.dbc"), ds)
        self.assertEqual(len(ds.messages), 7)
        self.assertTrue(all(m.protocol == "J1939" and m.extended for m in ds.messages))
        self.assertEqual(ds.buses["j1939_powertrain"].bitrate, 250000)
        dm1 = next(m for m in ds.messages if m.name == "DM1")
        self.assertEqual((dm1.payload, dm1.period_ms), (20, 1000))

        ds = Dataset()
        load_dbc(os.path.join(EX, "canopen_io.dbc"), ds)
        emcy = next(m for m in ds.messages if m.name == "Drive5_EMCY")
        self.assertEqual((emcy.send_type, emcy.min_interval_ms, emcy.protocol),
                         ("Event", 100, "CANopen"))


class Analysis(unittest.TestCase):
    def test_infographic_example(self):
        ds = Dataset()
        ds.buses["DEMO"] = Bus("DEMO", 500e3)
        for cid, per in ((0x100, 10), (0x200, 20), (0x300, 100)):
            ds.messages.append(Message("DEMO", hex(cid), cid, False, period_ms=per,
                                       frame_bits_override=130))
        res = run(ds)["DEMO"]
        self.assertAlmostEqual(res.load_max_pct, 4.16, places=6)
        self.assertEqual([round(r.load_max_pct, 2) for r in res.messages], [2.6, 1.3, 0.26])

    def test_davis_2007_example(self):
        """Classic counter-example: R_C is 3.5 ms (old analysis gave 3 ms)."""
        ds = Dataset()
        ds.buses["B"] = Bus("B", 125e3)
        for cid, per in ((1, 2.5), (2, 3.5), (3, 3.5)):
            ds.messages.append(Message("B", f"M{cid}", cid, False, period_ms=per,
                                       frame_bits_override=125))   # C = 1 ms
        res = run(ds)["B"]
        self.assertEqual([round(r.wcrt_ms, 3) for r in res.messages], [2.0, 3.0, 3.5])
        self.assertTrue(all(r.status == "OK" for r in res.messages))

    def test_overload_unbounded(self):
        ds = Dataset()
        ds.buses["B"] = Bus("B", 125e3)
        for cid in (1, 2):
            ds.messages.append(Message("B", f"M{cid}", cid, False, period_ms=1.5,
                                       frame_bits_override=125))
        res = run(ds)["B"]
        self.assertGreater(res.load_max_pct, 100)
        self.assertEqual(res.messages[1].status, "UNBOUNDED")
        self.assertEqual(res.status, "NG")

    def test_tp_and_duplicates(self):
        ds = Dataset()
        ds.buses["B"] = Bus("B", 250e3)
        ds.messages.append(Message("B", "BIG", j1939_build_id(6, 0xEF00, 0x10, 0x20), True,
                                   protocol="J1939", payload=20, period_ms=1000))
        ds.messages.append(Message("B", "A", 0x100, False, period_ms=10, source="f1"))
        ds.messages.append(Message("B", "A", 0x100, False, period_ms=10, source="f2"))
        res = run(ds)["B"]
        names = sorted(r.msg.name for r in res.messages)
        # RTS/CTS: RTS + CTS + 3 DT + EOMA, duplicate A counted once
        self.assertEqual(len(names), 7)
        self.assertIn("BIG.TP.CM_CTS", names)
        self.assertTrue(any("duplicates" in i.text for i in ds.issues))


class EndToEnd(unittest.TestCase):
    def test_template_and_multi_file(self):
        with tempfile.TemporaryDirectory() as d:
            tpl = os.path.join(d, "t.xlsx")
            write_template(tpl)
            ds = Dataset()
            load_table(tpl, ds)
            self.assertFalse([i for i in ds.issues if i.level == "ERROR"], ds.issues)
            res = run(ds)
            self.assertAlmostEqual(res["DEMO"].load_max_pct, 4.16, places=6)
            self.assertEqual(res["CAN1"].bus.bitrate, 250e3)
            self.assertEqual(res["CAN2"].bus.data_bitrate, 2e6)

            out = os.path.join(d, "r.xlsx")
            rc = main(["analyze", os.path.join(EX, "j1939_powertrain.dbc") + "@CAN1",
                       os.path.join(EX, "canopen_io.dbc") + "@CAN1",
                       os.path.join(EX, "extra_nodes.csv"), tpl, "-o", out])
            self.assertEqual(rc, 0)
            import openpyxl
            wb = openpyxl.load_workbook(out)
            self.assertEqual(wb.sheetnames,
                             ["Summary", "Messages", "Timing", "Top Load", "By ECU", "Issues"])


if __name__ == "__main__":
    unittest.main()
