"""The probe drives a real motor, so check on a fake wheel that it always lets go."""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from t100 import probe  # noqa: E402


class FakeWheel:
    """Moves on direct force above a threshold, optionally only when switched on."""

    def __init__(self, threshold=30, needs_enable=False, fail_after=None):
        self.threshold, self.on, self.x = threshold, not needs_enable, 0
        self.force, self.peak, self.sent, self.fail_after = 0, 0, [], fail_after
        self.magnitude = 0

    def record(self, *data):
        self.sent.append(data)
        if len(self.sent) == self.fail_after:
            raise KeyboardInterrupt

    def output(self, *data):
        probe.check_strength(data)
        self.record(*data)
        if data[0] == 0x40:
            self.force = data[1] - 0x80
        elif data[0] == 0x45:
            self.magnitude = data[2] - 256 if data[2] > 127 else data[2]
        elif data[0] == 0x4A:
            self.force = self.magnitude if data[2] == 1 else 0
        elif data == (0x4B, 1):
            self.on = True
        elif data == (0x4B, 3):
            self.force = 0
        if data[0] == 0x40:
            self.peak = max(self.peak, abs(data[1] - 0x80), abs(data[2] - 0x80))

    def set_feature(self, *data):
        self.record("feature", *data)

    def get_feature(self, report, size):
        return bytes((report, 1, 1))[:size]

    def position(self):
        if self.on and abs(self.force) >= self.threshold:
            self.x -= 40 if self.force > 0 else -40
        return self.x


class ProbeTest(unittest.TestCase):
    def run_probe(self, wheel):
        with mock.patch("time.sleep"):
            return probe.Probe(wheel, wheel.position, say=lambda *_: None).run()

    def test_finds_threshold_and_direction(self):
        wheel = FakeWheel(threshold=30)
        result = self.run_probe(wheel)["direct byte 1"]
        self.assertEqual(result, {"+": {"strength": 36, "steps": -40}, "-": {"strength": 36, "steps": 40}})
        self.assertEqual(wheel.force, 0)

    def test_detects_that_the_motor_must_be_switched_on(self):
        results = self.run_probe(FakeWheel(needs_enable=True))
        self.assertEqual(results["direct byte 1"], "no movement")
        self.assertIn("+", results["on, direct byte 1"])
        self.assertIn("+", results["on, stored effect"])

    def test_automatic_centering_does_not_count_as_movement(self):
        positions = [300, 200, 100, 50, 20, 18, 18, 18, 18, 18]
        wheel = FakeWheel()
        fake = probe.Probe(wheel, lambda: positions.pop(0) if len(positions) > 1 else positions[0],
                           say=lambda *_: None)
        with mock.patch("time.sleep"):
            fake.attempt("drift", fake.direct)
        self.assertEqual(fake.results["drift"], "no movement")

    def test_limit_and_final_release(self):
        wheel = FakeWheel(threshold=999)
        self.run_probe(wheel)
        self.assertGreater(wheel.peak, 0)
        self.assertLessEqual(wheel.peak, probe.LIMIT)
        self.assertEqual(wheel.sent[-2:], [(0x40, 0x80, 0x80, 0, 0), (0x4B, 3)])

    def test_too_strong_messages_are_refused(self):
        for message in ((0x40, 0, 0x80, 0, 0), (0x40, 0x80, 0, 0, 0), (0x40, 0xFF, 0x80, 0, 0),
                        (0x40, 0x80, 0x80, 0x80, 0), (0x45, 1, 0x7F), (0x45, 1, 0x80)):
            with self.assertRaises(ValueError):
                probe.check_strength(message)
        for message in ((0x40, 0x80, 0x80, 0, 0), (0x45, 1, probe.LIMIT), (0x45, 1, -probe.LIMIT & 0xFF)):
            probe.check_strength(message)

    def test_interrupt_releases_the_motor(self):
        for moment in range(1, 60):
            wheel = FakeWheel(threshold=999, fail_after=moment)
            with self.assertRaises(KeyboardInterrupt):
                self.run_probe(wheel)
            self.assertEqual(wheel.force, 0, f"interrupted at message {moment}")


if __name__ == "__main__":
    unittest.main()
