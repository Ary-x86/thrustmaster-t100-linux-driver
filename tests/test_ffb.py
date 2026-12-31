"""Force feedback tests. They use a fake device and never open a real one."""
import io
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
    def __init__(self, supported, moves=(0,)):
        self.supported, self.moves, self.fd = supported, list(moves), -1

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def bits(self, *_):
        return self.supported

    def absinfo(self, _):
        return {"value": self.moves.pop(0) if len(self.moves) > 1 else self.moves[0]}


class FakePlayer(ff.Player):
    """Keeps the real cleanup logic, but records instead of sending."""
    log = []

    def _write(self, code, value):
        self.log.append((code, value))

    def play(self, effect):
        self.ids.append(len(self.log))
        self.log.append(ff.decode(bytes(effect)))
        return self.ids[-1]

    def stop(self, effect_id):
        self.ids.remove(effect_id)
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
    def run_test(self, answers, moves=(0,), supported=(ff.FF_CONSTANT,), strength=20, sleep=None, limits=(0, 100)):
        FakePlayer.log = []
        device = FakeDevice(set(supported), moves)
        with mock.patch.object(evdev, "Device", lambda *a, **k: device), \
                mock.patch.object(ff, "Player", FakePlayer), \
                mock.patch.object(ffbtest, "driver_range", lambda: limits), \
                mock.patch("time.sleep", sleep or (lambda _: None)), \
                mock.patch("builtins.input", mock.Mock(side_effect=answers)), \
                redirect_stdout(io.StringIO()) as out:
            code = ffbtest.run("fake", strength)
        return code, out.getvalue(), FakePlayer.log

    def test_nothing_is_sent_without_confirmation(self):
        code, _, log = self.run_test(["no"])
        self.assertEqual((code, log), (1, []))

    def test_strength_is_limited(self):
        self.assertEqual(self.run_test([], strength=61)[2], [])
        self.assertEqual(self.run_test([], strength=0)[2], [])

    @staticmethod
    def motor(level, floor, limit):
        """What the driver sends for a level, see t100_shape() in kernel/hid-tmff.c."""
        if level < 0.02:
            return level * (floor + 0.02 * (limit - floor)) / 0.02
        return floor + level * (limit - floor)

    def test_motor_gets_the_requested_strength(self):
        for limits in ((0, 100), (0, 60), (15, 80), (15, 40), (30, 30)):
            for strength in (5, 14, 16, 20, 40, 60):
                log = self.run_test(["ready"], strength=strength, limits=limits)[2]
                first = next(entry for entry in log if isinstance(entry, dict))
                self.assertAlmostEqual(self.motor(first["level"] / 0x7FFF, *limits),
                                       min(strength, limits[1]), delta=0.2, msg=f"{limits} {strength}")

    def test_directions(self):
        self.assertIn("direction is right", self.run_test(["ready"], (0, -40, -40, 0))[1])
        self.assertIn("swapped", self.run_test(["ready"], (0, 40, 40, 0))[1])
        self.assertIn("did not move", self.run_test(["ready"])[1])

    def test_every_effect_is_stopped_and_within_strength(self):
        log = self.run_test(["ready", "", ""], (0, -40, -40, 0),
                            (ff.FF_CONSTANT, ff.FF_PERIODIC, ff.FF_SPRING))[2]
        effects = [entry for entry in log if isinstance(entry, dict)]
        self.assertEqual([e["type"] for e in effects], ["constant", "constant", "periodic", "spring"])
        self.assertEqual(log.count("stop"), 4)
        for effect in effects:
            force = max(abs(effect.get(k, 0)) for k in ("level", "magnitude", "right_coeff"))
            self.assertLessEqual(force, 0.2 * 0x7FFF + 1)

    def test_interrupt_stops_the_motor(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_test(["ready"], sleep=mock.Mock(side_effect=KeyboardInterrupt))
        self.assertEqual(FakePlayer.log[-1], "stop")


if __name__ == "__main__":
    unittest.main()
