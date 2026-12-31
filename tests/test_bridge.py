"""End-to-end test of the bridge with a simulated wheel on one side and a "game" on the other.

The simulated wheel has its own product ID, so a connected T100 is never used.
"""
import os
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "lib"))

from t100 import bridge, config, evdev, ff, virtual  # noqa: E402

TEST_PRODUCT = 0x0101


def wait_for(condition, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = condition()
        if result:
            return result
        time.sleep(0.01)
    raise AssertionError("timeout")


def open_when_ready(product):
    path = wait_for(lambda: evdev.find_wheels(product=product))[0]
    wait_for(lambda: os.access(path, os.R_OK | os.W_OK))
    return path


class Environment(unittest.TestCase):
    def test_real_wheel_is_hidden_and_other_entries_stay(self):
        self.assertEqual(bridge.environment({})[bridge.IGNORE], "0x044f/0xb65a")
        self.assertEqual(bridge.environment({bridge.IGNORE: "0x1/0x2"})[bridge.IGNORE], "0x1/0x2,0x044f/0xb65a")

    def test_command_runs_without_a_wheel_and_keeps_its_exit_code(self):
        tool = os.path.join(config.REPO, "bin", "t100")
        script = f"echo $1 ${bridge.IGNORE}; exit 7"
        result = subprocess.run([tool, "--device", "/dev/input/missing", "bridge", "--", "sh", "-c", script, "x", "--a b"],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 7)
        self.assertIn("--a b", result.stdout)
        self.assertIn("0x044f/0xb65a", result.stdout)

    def test_upper_half(self):
        self.assertEqual(bridge.upper_half({"min": -512, "max": 511, "value": 0}), (-1023, 1023, 512))
        self.assertEqual(bridge.upper_half({"min": 0, "max": 255, "value": 255}), (-255, 255, 255))


@unittest.skipUnless(os.access("/dev/uinput", os.W_OK), "needs write access to /dev/uinput")
class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.running = True
        self.log = []
        self.threads = []
        self.wheel = virtual.Wheel(virtual.AXES, virtual.BUTTONS, virtual.EXTENDED, product=TEST_PRODUCT)
        self.addCleanup(self.wheel.close)
        self.start(lambda: self.log.extend(self.wheel.requests(0.05)))
        path = open_when_ready(TEST_PRODUCT)
        before = set(evdev.find_wheels(product=bridge.PRODUCT))
        self.bridge = bridge.Bridge(path)
        self.start(lambda: self.bridge.step(0.05))
        new = wait_for(lambda: set(evdev.find_wheels(product=bridge.PRODUCT)) - before).pop()
        wait_for(lambda: os.access(new, os.R_OK | os.W_OK))
        self.game = evdev.Device(new, write=True)
        self.addCleanup(self.stop)

    def start(self, work):
        def loop():
            while self.running:
                work()
        self.threads.append(threading.Thread(target=loop, daemon=True))
        self.threads[-1].start()

    def stop(self):
        self.game.close()
        time.sleep(0.2)
        self.running = False
        for thread in self.threads:
            thread.join(2)
        self.bridge.__exit__()

    def test_input_uses_the_upper_half(self):
        info = self.game.absinfo(evdev.ABS_X)
        self.assertEqual((info["min"], info["max"], info["value"]), (-1023, 1023, 512))
        self.assertEqual(self.game.absinfo(evdev.ABS_RZ)["value"], 255)
        for real, expected in ((-512, 0), (-200, 312), (511, 1023), (0, 512)):
            self.wheel.send((evdev.EV_ABS, evdev.ABS_X, real))
            wait_for(lambda: self.game.absinfo(evdev.ABS_X)["value"] == expected)
        self.wheel.send((evdev.EV_ABS, evdev.ABS_RZ, 0), (evdev.EV_KEY, evdev.BTN_JOYSTICK + 5, 1),
                        (evdev.EV_ABS, evdev.ABS_HAT0X, -1))
        wait_for(lambda: self.game.absinfo(evdev.ABS_RZ)["value"] == 0)
        self.assertEqual(self.game.pressed(), {evdev.BTN_JOYSTICK + 5})
        self.assertEqual(self.game.absinfo(evdev.ABS_HAT0X)["value"], -1)

    def test_forces_reach_the_wheel(self):
        self.assertEqual(self.game.bits(evdev.EV_FF, 16), set(virtual.EXTENDED))
        with ff.Player(self.game) as player:
            player._write(ff.FF_GAIN, 0x8000)
            first = player.play(ff.constant(0.5))
            second = player.play(ff.sine(0.25, period=40, length=500))
            update = ff.constant(-0.75)
            ff.set_effect_id(update, first)
            self.assertEqual(player.play(update), first)
            wait_for(lambda: sum(e["event"] == "play" for e in self.log) == 3)
            player.ids.remove(first)
            player.stop(second)
            wait_for(lambda: self.log[-1]["event"] == "erase")
        uploads = [e for e in self.log if e["event"] == "upload"]
        self.assertEqual([(e["type"], e.get("level", e.get("magnitude"))) for e in uploads],
                         [("constant", 16384), ("periodic", 8192), ("constant", -24575)])
        self.assertIn(("gain", 0x8000), [(e["event"], e.get("value")) for e in self.log])
        self.assertEqual(self.bridge.effects, {})

    def test_wheel_is_released_when_the_game_dies(self):
        ff.Player(self.game).play(ff.constant(1))
        wait_for(lambda: any(e["event"] == "play" for e in self.log))
        self.game.close()
        wait_for(lambda: self.log[-1]["event"] == "erase")
        self.assertEqual(self.bridge.effects, {})


if __name__ == "__main__":
    unittest.main()
