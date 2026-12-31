"""Tests for the translation of USB force feedback messages into Linux effects."""
import os
import struct
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from t100 import ff, pid, uhid, virtual  # noqa: E402

TYPES = pid.supported_types(virtual.EVERYTHING)


def report_sizes(descriptor):
    """Return {(main item, report id): bits} and check that collections are closed."""
    sizes, size, count, number, depth, i = {}, 0, 0, 0, 0, 0
    while i < len(descriptor):
        tag, length = descriptor[i] & 0xFC, (0, 1, 2, 4)[descriptor[i] & 3]
        value = int.from_bytes(descriptor[i + 1:i + 1 + length], "little")
        i += 1 + length
        if tag == 0x74:
            size = value
        elif tag == 0x94:
            count = value
        elif tag == 0x84:
            number = value
        elif tag in (0x80, 0x90):
            sizes[tag, number] = sizes.get((tag, number), 0) + size * count
        elif tag == 0xA0:
            depth += 1
        elif tag == 0xC0:
            depth -= 1
    assert depth == 0
    return sizes


class FakeWheel:
    def __init__(self):
        self.log, self.next = [], 5

    def upload(self, effect):
        info = ff.decode(bytes(effect))
        new = info["id"] == -1
        if new:
            info["id"], self.next = self.next, self.next + 1
        self.log.append(("new" if new else "update", info))
        return info["id"]

    def erase(self, effect_id):
        self.log.append(("erase", effect_id))

    def write(self, code, value):
        self.log.append(("write", code, value))


class Descriptor(unittest.TestCase):
    def test_reports_have_the_size_we_decode(self):
        sizes = report_sizes(uhid.descriptor(17, TYPES))
        for number, layout in pid.FORMATS.items():
            self.assertEqual(sizes[0x90, number], 8 * struct.calcsize(layout), number)
        self.assertEqual(sizes[0x80, uhid.INPUT_REPORT],
                         8 * (len(uhid.input_report((0, 0, 0), (0, 0), (), 17)) - 1))
        self.assertEqual(sizes[0x80, pid.STATE], 16)

    def test_only_supported_effects_are_offered(self):
        self.assertEqual(pid.supported_types(virtual.STOCK), [ff.FF_CONSTANT])
        sizes = report_sizes(uhid.descriptor(17, pid.supported_types(virtual.STOCK)))
        self.assertNotIn((0x90, pid.PERIODIC), sizes)
        self.assertNotIn((0x90, pid.CONDITION), sizes)
        self.assertEqual(set(report_sizes(uhid.descriptor(16, []))), {(0x80, 1)})

    def test_input_report(self):
        report = uhid.input_report((0, 0x8000, 0xFFFF), (-1, 0), {1, 17}, 17)
        self.assertEqual(report.hex(), "01" "00000000" "00800000" "ffff0000" "07" "010001")


class Forces(unittest.TestCase):
    def setUp(self):
        self.wheel, self.states = FakeWheel(), []
        self.forces = pid.Forces(self.wheel, TYPES, lambda *state: self.states.append(state))

    def tell(self, report, *values):
        self.forces.report(bytes([report]) + struct.pack(pid.FORMATS[report], *values))

    def effect(self, index, kind, length=pid.FOREVER, gain=100, direction=9000):
        self.tell(pid.EFFECT, index, TYPES.index(kind) + 1, length, 0, 0, 0, gain, 0xFF, 5, direction, 0)

    def test_constant_force(self):
        self.effect(1, ff.FF_CONSTANT, gain=50)
        self.tell(pid.CONSTANT, 1, -20000)
        self.tell(pid.OPERATION, 1, pid.START, 0xFF)
        self.tell(pid.OPERATION, 1, pid.STOP, 0)
        kinds = [entry[0] for entry in self.wheel.log]
        self.assertEqual(kinds, ["new", "update", "write", "write"])
        info = self.wheel.log[1][1]
        self.assertEqual((info["id"], info["level"], info["length"], info["direction"]), (5, -10000, 0, ff.LEFT))
        self.assertEqual(self.wheel.log[2:], [("write", 5, 0x7FFFFFFF), ("write", 5, 0)])
        self.assertEqual(self.states, [(2, 1), (6, 1), (2, 1)])

    def test_vibration(self):
        self.tell(pid.PERIODIC, 2, 0x7FFF, -100, 9000, 50)
        self.assertEqual(self.wheel.log, [])  # the type is not known yet
        self.effect(2, ff.FF_SQUARE, length=300, direction=27000)
        info = self.wheel.log[0][1]
        self.assertEqual([info[k] for k in ("wave", "magnitude", "offset", "phase", "period", "length", "direction")],
                         ["square", 0x7FFF, -100, 0x4000, 50, 300, ff.RIGHT])

    def test_spring_uses_only_the_first_axis(self):
        self.effect(3, ff.FF_SPRING)
        self.tell(pid.CONDITION, 3, 0, 10, 20000, -20000, 30000, 40000, 50)
        self.tell(pid.CONDITION, 3, 1, 0, 0, 0, 0, 0, 0)
        self.assertEqual(len(self.wheel.log), 2)
        info = self.wheel.log[1][1]
        self.assertEqual([info[k] for k in ("center", "right_coeff", "left_coeff", "right_saturation",
                                            "left_saturation", "deadband")], [10, 20000, -20000, 30000, 40000, 50])

    def test_gain_pause_and_reset(self):
        self.effect(1, ff.FF_CONSTANT)
        self.wheel.log.clear()
        self.tell(pid.DEVICE_GAIN, 50)
        for action in (pid.PAUSE, pid.CONTINUE, pid.DISABLE, pid.ENABLE):
            self.tell(pid.DEVICE_CONTROL, action)
        gains = [value for _, code, value in self.wheel.log if code == ff.FF_GAIN]
        self.assertEqual(gains, [0x7FFF, 0, 0x7FFF, 0, 0x7FFF])
        self.tell(pid.DEVICE_CONTROL, pid.RESET)
        self.assertIn(("erase", 5), self.wheel.log)
        self.assertEqual(self.forces.ids, {})

    def test_a_changed_type_creates_a_new_effect(self):
        self.effect(1, ff.FF_CONSTANT)
        self.effect(1, ff.FF_SINE)
        self.assertEqual([entry[0] for entry in self.wheel.log], ["new", "erase", "new"])

    def test_garbage_is_ignored(self):
        for data in (b"", b"\x04", b"\x63" * 40, bytes([pid.CONSTANT, 1])):
            self.forces.report(data)
        self.tell(pid.OPERATION, 9, pid.START, 1)
        self.effect(1, ff.FF_CONSTANT)
        self.tell(pid.EFFECT, 1, 99, 0, 0, 0, 0, 0, 0, 0, 0, 0)
        self.assertEqual([entry[0] for entry in self.wheel.log], ["new", "erase"])


if __name__ == "__main__":
    unittest.main()
