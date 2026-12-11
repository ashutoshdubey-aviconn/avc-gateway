"""Meter reader script (deploy/gateway/meter/openhab_script.py)."""

import importlib.util
import os
import struct
import tempfile
from unittest import TestCase, mock

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
spec = importlib.util.spec_from_file_location(
    "meter_script", os.path.join(ROOT, "deploy/gateway/meter/openhab_script.py")
)
meter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(meter)


class Endian:
    Big = ">"


class Decoder:
    def __init__(self, regs):
        self.raw = struct.pack(">HH", *regs)

    @classmethod
    def fromRegisters(cls, regs, byteorder, wordorder):
        return cls(regs)

    def decode_32bit_float(self):
        return struct.unpack(">f", self.raw)[0]

    def decode_32bit_int(self):
        return struct.unpack(">i", self.raw)[0]


def regs_for(value):
    return list(struct.unpack(">HH", struct.pack(">f", value)))


class FakeModbus:
    opened = []

    def __init__(self, port, **kw):
        self.port = port
        FakeModbus.opened.append(port)

    def connect(self):
        return True

    def read_holding_registers(self, address, count, unit, **kw):
        return mock.Mock(registers=regs_for(1234.5) + regs_for(7.25), isError=lambda: False)

    def close(self):
        pass


METER = {
    "meter_name": "meter10",
    "port": "BUS2",
    "baud_rate": 9600,
    "byte_size": 8,
    "parity": "N",
    "stop_bits": 1,
    "method": "rtu",
    "timeout": 10,
    "register_type": "holding",
    "data_type": "float32",
    "starting_address": 2130,
    "length": 4,
    "slave_id": 1,
    "password": "x",
    "pwdEnable": 1,
}
ITEMS = [
    {"meter_name1": "meter10", "topic": "L1", "register": 0, "byte_order": "Big", "word_order": "Big"},
    {"meter_name1": "meter10", "topic": "L2", "register": 1, "byte_order": "Big", "word_order": "Big"},
]


class ResolvePortTests(TestCase):
    def test_bus_names(self):
        with mock.patch.object(meter.os.path, "exists", return_value=True):
            self.assertEqual(meter.resolve_port("BUS1"), "/dev/rs485-bus1")
            self.assertEqual(meter.resolve_port("bus2"), "/dev/rs485-bus2")
            self.assertEqual(meter.resolve_port("/dev/ttyUSB3"), "/dev/ttyUSB3")

    def test_missing_converter_is_none(self):
        with mock.patch.object(meter.os.path, "exists", return_value=False):
            self.assertIsNone(meter.resolve_port("BUS1"))

    def test_auto_prefers_acm_like_field_script(self):
        def fake_glob(p):
            return {"/dev/ttyACM*": [], "/dev/ttyUSB*": ["/dev/ttyUSB1", "/dev/ttyUSB0"]}[p]

        with mock.patch.object(meter.glob, "glob", side_effect=fake_glob):
            self.assertEqual(meter.resolve_port("AUTO"), "/dev/ttyUSB0")
        with mock.patch.object(meter.glob, "glob", return_value=[]):
            self.assertIsNone(meter.resolve_port("AUTO"))


class ReaderTests(TestCase):
    def reader(self):
        sent = []
        r = meter.Reader([dict(METER)], ITEMS, lambda t, v: sent.append((t, v)), FakeModbus, Decoder, Endian)
        return r, sent

    def test_reads_and_publishes_each_item(self):
        r, sent = self.reader()
        with mock.patch.object(meter, "resolve_port", return_value="/dev/rs485-bus2"), mock.patch.object(
            meter.time, "sleep"
        ):
            r.cycle()
        self.assertEqual(sent, [("L1", 1234.5), ("L2", 7.25)])

    def test_missing_converter_skips_meter_without_error(self):
        r, sent = self.reader()
        with mock.patch.object(meter, "resolve_port", return_value=None):
            r.cycle()
            r.cycle()
        self.assertEqual(sent, [])
        self.assertEqual(r.missing, {"BUS2"})
        with mock.patch.object(meter, "resolve_port", return_value="/dev/rs485-bus2"), mock.patch.object(
            meter.time, "sleep"
        ):
            r.cycle()
        self.assertEqual(len(sent), 2)
        self.assertEqual(r.missing, set())


class ConfigTests(TestCase):
    def test_csv_and_conf(self):
        d = tempfile.mkdtemp()
        with open(os.path.join(d, "newopenhab.csv"), "w") as f:
            f.write(
                "MeterName|UsbPort|Baudrate|ByteSize|Parity|StopBits|Method|Timeout|RegisterType|DataType|"
                "StartingAddress|Length|MeterID|Password|IsPwdEnable\npoll_time|300\n"
                "meter10|BUS1|9600|8|N|1|rtu|10|holding|float32|2130|12|1|PW|1 \n"
            )
        with open(os.path.join(d, "meter.conf"), "w") as f:
            f.write("# site 132\nTOPIC_PREFIX=/asem/aviconn/132/avc_x_1/out/\n")
        poll, meters = meter.read_meters(os.path.join(d, "newopenhab.csv"))
        self.assertEqual((poll, meters[0]["port"], meters[0]["pwdEnable"]), (300, "BUS1", 1))
        self.assertEqual(
            meter.read_conf(os.path.join(d, "meter.conf"))["TOPIC_PREFIX"], "/asem/aviconn/132/avc_x_1/out"
        )
        with open(os.path.join(d, "bad.conf"), "w") as f:
            f.write("X=1\n")
        with self.assertRaises(SystemExit):
            meter.read_conf(os.path.join(d, "bad.conf"))
