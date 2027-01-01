"""Force feedback tests. They use a fake device and never open a real one."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from t100 import evdev, ff, ffbtest  # noqa: E402

C_REFERENCE = r"""
#include <linux/input.h>
#include <stdio.h>
#include <string.h>
static void dump(struct ff_effect *e)
{
	unsigned char *p = (void *)e;
	for (size_t i = 0; i < sizeof(*e); i++) printf("%02x", p[i]);
	printf("\n");
}
int main(void)
{
	struct ff_effect e;
	memset(&e, 0, sizeof(e));
	e.type = FF_CONSTANT; e.id = -1; e.direction = 0x4000; e.replay.length = 400;
	e.u.constant.level = -6553;
	dump(&e);
	memset(&e, 0, sizeof(e));
	e.type = FF_PERIODIC; e.id = -1; e.direction = 0x4000;
	e.u.periodic.waveform = FF_SINE; e.u.periodic.period = 60; e.u.periodic.magnitude = 6553;
	dump(&e);
	memset(&e, 0, sizeof(e));
	e.type = FF_SPRING; e.id = -1;
	e.u.condition[0].right_saturation = e.u.condition[0].left_saturation = 0xffff;
	e.u.condition[0].right_coeff = e.u.condition[0].left_coeff = 6553;
	dump(&e);
	printf("%lx %lx %lx\n", (long)EVIOCSFF, (long)EVIOCRMFF, (long)EVIOCGABS(0));
	return 0;
}
"""


class FakeDevice:
    """A wheel in memory. push and spring are the steps it moves each time its position is read."""

    def __init__(self, supported, push=0, spring=0, own_spring=0, position=0):
        self.supported, self.push, self.spring, self.own_spring = supported, push, spring, own_spring
        self.position, self.playing, self.fd = position, None, -1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def bits(self, *_):
        return self.supported

    def absinfo(self, _):
        kind = self.playing and self.playing["type"]
        center = self.own_spring + (self.spring if kind == "spring" else 0)
        if kind == "constant":
            self.position -= self.push if self.playing["level"] > 0 else -self.push
        elif self.position:
            step = center if abs(self.position) > center else abs(self.position)
            self.position -= step if self.position > 0 else -step
        return {"value": self.position}


class FakePlayer(ff.Player):
    """Keeps the real cleanup logic, but records instead of sending."""
    log = []

    def _write(self, code, value):
        self.log.append((code, value))

    def play(self, effect):
        self.ids.append(len(self.log))
        self.dev.playing = ff.decode(bytes(effect))
        self.log.append(self.dev.playing)
        return self.ids[-1]

    def stop(self, effect_id):
        self.ids.remove(effect_id)
        self.dev.playing = None
        self.log.append("stop")


class EffectLayout(unittest.TestCase):
    def test_matches_kernel_header(self):
        with tempfile.TemporaryDirectory() as folder:
            source, binary = os.path.join(folder, "ref.c"), os.path.join(folder, "ref")
            with open(source, "w") as f:
                f.write(C_REFERENCE)
            try:
                subprocess.run(["cc", "-o", binary, source], check=True)
            except FileNotFoundError:
                self.skipTest("no C compiler")
            constant, sine, spring, ioctls = subprocess.check_output([binary], text=True).split("\n")[:4]
        self.assertEqual(ff.constant(-0.2, 400).hex(), constant)
        self.assertEqual(ff.sine(0.2, 60).hex(), sine)
        self.assertEqual(ff.spring(0.2).hex(), spring)
        self.assertEqual([f"{n:x}" for n in (ff.EVIOCSFF, ff.EVIOCRMFF, evdev._ior(0x40, 24))], ioctls.split())


class GuidedTest(unittest.TestCase):
    ALL = (ff.FF_CONSTANT, ff.FF_PERIODIC, ff.FF_SPRING)

    def run_test(self, supported=(ff.FF_CONSTANT,), strength=20, sleep=None, limits=(0, 100), start="ready",
                 turned=-300, output=None, **wheel):
        """Answers the questions the way a person would."""
        FakePlayer.log = []
        self.asked = []
        self.device = device = FakeDevice(set(supported), **wheel)

        def answer(question):
            self.asked.append(question)
            self.assertIsNone(device.playing, "a question while the motor runs")
            if "to the middle" in question:
                device.position = 0
            return start if "ready" in question else "no"

        def turn(_):
            if "quarter turn" in out.getvalue() and "let go" not in out.getvalue():
                device.position = turned

        with mock.patch.object(evdev, "Device", lambda *a, **k: device), \
                mock.patch.object(ff, "Player", FakePlayer), \
                mock.patch.object(ffbtest, "driver_range", lambda: limits), \
                mock.patch("time.sleep", sleep or turn), \
                mock.patch("builtins.input", answer), \
                redirect_stdout(io.StringIO()) as out:
            code = ffbtest.run("fake", strength, output)
        return code, out.getvalue(), FakePlayer.log

    def test_nothing_is_sent_without_confirmation(self):
        code, _, log = self.run_test(start="no")
        self.assertEqual((code, log), (1, []))

    def test_strength_is_limited(self):
        self.assertEqual(self.run_test(strength=61)[2], [])
        self.assertEqual(self.run_test(strength=0)[2], [])

    @staticmethod
    def motor(level, floor, limit):
        """What the driver sends for a level, see t100_shape() in kernel/hid-tmff.c."""
        if level < 0.02:
            return level * (floor + 0.02 * (limit - floor)) / 0.02
        return floor + level * (limit - floor)

    def test_motor_gets_the_requested_strength(self):
        for limits in ((0, 100), (0, 60), (15, 80), (15, 40), (30, 30)):
            for strength in (5, 14, 16, 20, 40, 60):
                log = self.run_test(strength=strength, limits=limits)[2]
                first = next(entry for entry in log if isinstance(entry, dict))
                self.assertAlmostEqual(self.motor(first["level"] / 0x7FFF, *limits),
                                       min(strength, limits[1]), delta=0.2, msg=f"{limits} {strength}")

    def test_directions(self):
        self.assertIn("direction is right", self.run_test(push=2, own_spring=3)[1])
        self.assertIn("swapped", self.run_test(push=-2, own_spring=3)[1])
        self.assertIn("did not move", self.run_test()[1])

    def test_pushes_start_in_the_middle(self):
        out = self.run_test(push=2, position=-500)[1]
        self.assertIn("500 steps left of the middle", self.asked[1])
        self.assertIn("direction is right", out)

    def test_spring(self):
        for wheel, expected in (({"spring": 5}, "The spring works"),
                                ({}, "does not bring the wheel back"),
                                ({"spring": -5}, "AWAY from the middle"),
                                ({"spring": 5, "own_spring": 5}, "centers itself"),
                                ({"spring": 5, "turned": -20}, "not turned far enough")):
            self.assertIn(expected, self.run_test(self.ALL, **wheel)[1], wheel)

    def test_measurements_are_saved(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "new", "test.json")
            self.run_test(self.ALL, push=2, spring=5, position=10, output=path)
            with open(path) as f:
                saved = json.load(f)
        self.assertEqual(saved["light"], "no")
        self.assertLess(saved["push 1"][-1], 0)
        self.assertEqual(saved["spring"][0], -295)

    def test_every_effect_is_stopped_and_within_strength(self):
        log = self.run_test(self.ALL, push=2)[2]
        effects = [entry for entry in log if isinstance(entry, dict)]
        self.assertEqual([e["type"] for e in effects], ["constant", "constant", "periodic", "spring"])
        self.assertEqual(log.count("stop"), 4)
        for effect in effects:
            force = max(abs(effect.get(k, 0)) for k in ("level", "magnitude", "right_coeff"))
            self.assertLessEqual(force, 0.2 * 0x7FFF + 1)

    def test_interrupt_stops_the_motor(self):
        def sleep(_):
            if self.device.playing:
                raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_test(sleep=sleep)
        self.assertEqual(FakePlayer.log[-1], "stop")


if __name__ == "__main__":
    unittest.main()
