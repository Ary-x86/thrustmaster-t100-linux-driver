"""Tests for the guided recording, using scripted input instead of a wheel."""
import io
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from t100 import capture, evdev  # noqa: E402

CONTROLS = [("A", "a"), ("B", "b"), ("C", "c")]


def press(number):
    return (evdev.EV_KEY, evdev.BTN_JOYSTICK + number - 1, 1)


class Script:
    """Feeds button presses (tuples) and typed lines (strings) in order."""

    def __init__(self, *steps):
        self.steps = list(steps)

    def drain(self):
        pass

    def read(self, _timeout):
        return [self.steps.pop(0)] if self.steps and isinstance(self.steps[0], tuple) else []

    def line(self):
        return self.steps.pop(0) if self.steps and isinstance(self.steps[0], str) else None


class Recording(unittest.TestCase):
    def record(self, *steps):
        script = Script(*steps)
        with mock.patch.object(capture, "_stdin_line", script.line), redirect_stdout(io.StringIO()):
            result = capture.record_controls(script, CONTROLS)
        return {key: value and value.get("button", value.get("value")) for key, value in result.items()}

    def test_in_order(self):
        self.assertEqual(self.record(press(1), press(2), press(3)), {"A": 1, "B": 2, "C": 3})

    def test_skip(self):
        self.assertEqual(self.record(press(1), "", press(3)), {"A": 1, "B": None, "C": 3})

    def test_go_back(self):
        self.assertEqual(self.record("b", press(9), "b", press(1), press(2), press(3)), {"A": 1, "B": 2, "C": 3})

    def test_same_button_twice_is_refused(self):
        self.assertEqual(self.record(press(1), press(1), press(2), press(3)), {"A": 1, "B": 2, "C": 3})

    def test_dpad(self):
        up = (evdev.EV_ABS, evdev.ABS_HAT0Y, -1)
        release = (evdev.EV_ABS, evdev.ABS_HAT0Y, 0)
        self.assertEqual(self.record(up, release, press(2), press(3)), {"A": -1, "B": 2, "C": 3})


class Pedals(unittest.TestCase):
    RANGES = {"X": (-512, 511), "Y": (0, 255), "RZ": (0, 255)}
    REST = {"X": 0, "Y": 255, "RZ": 255}

    def test_modes(self):
        gas = capture.pressed_pedal(self.REST, {"X": 0, "Y": 255, "RZ": 0}, self.RANGES)
        brake = capture.pressed_pedal(self.REST, {"X": 0, "Y": 0, "RZ": 255}, self.RANGES)
        self.assertEqual((gas["axis"], brake["axis"]), ("RZ", "Y"))
        self.assertEqual(capture.pedal_mode(gas, brake), "separate")
        self.assertEqual(capture.pedal_mode(gas, gas), "combined")
        self.assertIsNone(capture.pressed_pedal(self.REST, dict(self.REST, X=400), self.RANGES))


if __name__ == "__main__":
    unittest.main()
