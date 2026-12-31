"""End-to-end test of the bridge with a simulated wheel on one side and a "game" on the other.

The simulated wheel has its own product ID, so a connected T100 is never used. The game
side needs access to the virtual wheel, so run ./install.sh first or it is skipped.
"""
import glob
import os
import select
import struct
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from t100 import bridge, config, evdev, ff, pid, uhid, virtual  # noqa: E402

TEST_PRODUCT = 0x0101
PHYS = os.environ.get("T100_TEST_PHYS")  # for systems whose udev rules look at this


def wait_for(condition, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = condition()
        if result:
            return result
        time.sleep(0.01)
    raise AssertionError("timeout")


def hidraws():
    pattern = f"/sys/bus/hid/devices/0003:{evdev.VENDOR:04X}:{bridge.PRODUCT:04X}.*/hidraw/*"
    return {"/dev/" + os.path.basename(path) for path in glob.glob(pattern)}


class Environment(unittest.TestCase):
    def test_real_wheel_is_hidden_and_other_entries_stay(self):
        plain = bridge.environment({})
        self.assertEqual(plain[bridge.IGNORE], "0x044f/0xb65a")
        self.assertEqual(plain[bridge.HIDRAW], "0x044f/0x0100")
        merged = bridge.environment({bridge.IGNORE: "0x1/0x2", bridge.HIDRAW: "1"})
        self.assertEqual(merged[bridge.IGNORE], "0x1/0x2,0x044f/0xb65a")
        self.assertEqual(merged[bridge.HIDRAW], "1")

    def test_command_runs_without_a_wheel_and_keeps_its_exit_code(self):
        tool = os.path.join(config.REPO, "bin", "t100")
        script = f"echo $1 ${bridge.IGNORE}; exit 7"
        result = subprocess.run([tool, "--device", "/dev/input/missing", "bridge", "--", "sh", "-c", script, "x", "--a b"],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 7)
        self.assertIn("--a b", result.stdout)
        self.assertIn("0x044f/0xb65a", result.stdout)

    def test_scale(self):
        steering, pedal = {"min": -512, "max": 511}, {"min": 0, "max": 255}
        self.assertEqual([bridge.scale(steering, v) for v in (-600, -512, 0, 511)], [0, 0, 32799, 65535])
        self.assertEqual([bridge.scale(pedal, v) for v in (0, 128, 255)], [0, 32896, 65535])


@unittest.skipUnless(os.access("/dev/uinput", os.W_OK) and os.access("/dev/uhid", os.W_OK),
                     "needs write access to /dev/uinput and /dev/uhid")
class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.log, self.game = [], -1
        self.wheel = virtual.Wheel(virtual.AXES, virtual.BUTTONS, virtual.EXTENDED, product=TEST_PRODUCT)
        self.addCleanup(self.wheel.close)
        self.start(lambda: self.log.extend(self.wheel.requests(0.05)))
        path = wait_for(lambda: evdev.find_wheels(product=TEST_PRODUCT))[0]
        wait_for(lambda: os.access(path, os.R_OK | os.W_OK))
        before = hidraws()
        self.bridge = bridge.Bridge(path, **({"phys": PHYS.encode()} if PHYS else {}))
        self.stop_stepping = self.start(lambda: self.bridge.step(0.05))
        self.addCleanup(lambda: self.bridge and self.end_bridge())
        self.addCleanup(self.leave)
        node = wait_for(lambda: hidraws() - before).pop()
        try:
            wait_for(lambda: os.access(node, os.R_OK | os.W_OK), 1)
        except AssertionError:
            self.skipTest(f"no permission for {node}, run ./install.sh")
        self.game = os.open(node, os.O_RDWR | os.O_NONBLOCK)

    def start(self, work):
        """Repeat work in the background. Returns a function that ends it."""
        ended = threading.Event()

        def loop():
            while not ended.is_set():
                work()
        thread = threading.Thread(target=loop, daemon=True)
        thread.start()

        def end():
            ended.set()
            thread.join(2)
        self.addCleanup(end)
        return end

    def end_bridge(self):
        self.stop_stepping()
        self.bridge.__exit__()
        self.bridge = None

    def leave(self):
        if self.game >= 0:
            os.close(self.game)
            self.game = -1

    def read(self, number, matches):
        """Wait for an input report that matches."""
        def attempt():
            if not select.select([self.game], [], [], 0.1)[0]:
                return None
            data = os.read(self.game, 64)
            return data if data[0] == number and matches(data) else None
        return wait_for(attempt)

    def tell(self, report, *values):
        os.write(self.game, bytes([report]) + struct.pack(pid.FORMATS[report], *values))

    def test_input(self):
        self.read(uhid.INPUT_REPORT, lambda d: struct.unpack_from("<3I", d, 1) == (32799, 65535, 65535))
        for real, expected in ((-512, 0), (-200, 19987), (511, 65535), (0, 32799)):
            self.wheel.send((evdev.EV_ABS, evdev.ABS_X, real))
            self.read(uhid.INPUT_REPORT, lambda d: struct.unpack_from("<I", d, 1)[0] == expected)
        self.wheel.send((evdev.EV_ABS, evdev.ABS_RZ, 0), (evdev.EV_KEY, evdev.BTN_JOYSTICK + 5, 1),
                        (evdev.EV_ABS, evdev.ABS_HAT0X, -1))
        data = self.read(uhid.INPUT_REPORT, lambda d: d[14] == 1 << 5)
        self.assertEqual(struct.unpack_from("<3IB", data, 1), (32799, 65535, 0, 7))

    def test_forces_reach_the_wheel_and_can_be_reset(self):
        types = pid.supported_types(virtual.EXTENDED)
        self.tell(pid.DEVICE_GAIN, 50)
        self.tell(pid.EFFECT, 1, types.index(ff.FF_CONSTANT) + 1, pid.FOREVER, 0, 0, 0, 100, 0xFF, 5, 9000, 0)
        self.tell(pid.CONSTANT, 1, -12000)
        self.tell(pid.OPERATION, 1, pid.START, 0xFF)
        self.read(pid.STATE, lambda d: d[1:3] == bytes((pid.ENABLED | pid.PLAYING, 1)))
        wait_for(lambda: any(e["event"] == "play" for e in self.log))
        self.assertIn(("gain", 0x7FFF), [(e["event"], e.get("value")) for e in self.log])
        force = [e for e in self.log if e["event"] == "upload"][-1]
        self.assertEqual((force["type"], force["level"], force["direction"], force["length"]),
                         ("constant", -12000, ff.LEFT, 0))
        self.tell(pid.DEVICE_CONTROL, pid.RESET)
        wait_for(lambda: self.log[-2]["event"] == "erase")
        self.assertEqual(self.bridge.forces.ids, {})

    def test_forces_stop_when_the_bridge_ends(self):
        self.tell(pid.EFFECT, 1, 1, pid.FOREVER, 0, 0, 0, 100, 0xFF, 5, 9000, 0)
        self.tell(pid.OPERATION, 1, pid.START, 0xFF)
        wait_for(lambda: any(e["event"] == "play" for e in self.log))
        self.end_bridge()
        wait_for(lambda: self.log[-1]["event"] == "erase")


if __name__ == "__main__":
    unittest.main()
