"""Find out which force feedback messages make the motor move.

Talks to the wheel directly instead of through the driver, so it needs root.
Every attempt starts weak, gets stronger step by step and ends as soon as the
wheel moves. The motor is released after every attempt.
"""
import fcntl
import glob
import json
import os
import time

from . import evdev

LIMIT = 76       # of 127, about 60%
STEP = 12
MOVED = 12       # of 1024 steering steps
PULSE = 0.25     # seconds

CONSTANT, SPRING = 1, 2
START, STOP = 1, 3
ENABLE_MOTOR, STOP_ALL = 1, 3


def find_hidraw(sysfs="/sys/class/hidraw"):
    wanted = f"{evdev.VENDOR:08X}:{evdev.PRODUCT:08X}"
    for path in glob.glob(os.path.join(sysfs, "hidraw*")):
        with open(os.path.join(path, "device", "uevent")) as f:
            if wanted in f.read().upper():
                return "/dev/" + os.path.basename(path)
    return None


def check_strength(data):
    """Refuse a message that asks for more than LIMIT."""
    forces = ()
    if data[0] == 0x40:       # two axes, 0x80 is neutral, 0 would be full force
        forces = data[1] - 0x80, data[2] - 0x80
        if any(data[3:]):
            raise ValueError("the last bytes of the direct message must stay 0")
    elif data[0] == 0x45:     # signed
        forces = (data[2] ^ 0x80) - 0x80,
    if any(abs(force) > LIMIT for force in forces):
        raise ValueError(f"force above the limit: {bytes(data).hex(' ')}")


class Raw:
    """Sends HID reports to the wheel."""

    def __init__(self, path):
        self.fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)

    def close(self):
        os.close(self.fd)

    def output(self, *data):
        check_strength(data)
        os.write(self.fd, bytes(data))

    def set_feature(self, *data):
        fcntl.ioctl(self.fd, (3 << 30) | (len(data) << 16) | (ord("H") << 8) | 0x06, bytes(data))

    def get_feature(self, report, size):
        buffer = bytearray([report] + [0] * (size - 1))
        got = fcntl.ioctl(self.fd, (3 << 30) | (size << 16) | (ord("H") << 8) | 0x07, buffer, True)
        return bytes(buffer[:got])


class Probe:
    def __init__(self, raw, position, say=print):
        self.raw, self.position, self.say = raw, position, say
        self.results = {}
        self.block = None

    def release(self):
        """Let go of the motor in every way we know."""
        messages = [(0x40, 0x80, 0x80, 0, 0), (0x4B, STOP_ALL)]
        if self.block:
            messages.insert(1, (0x4A, self.block, STOP))
        for message in messages:
            try:
                self.raw.output(*message)
            except OSError as error:
                self.say(f"   (stop message {message[0]:#x} failed: {error})")

    def read(self, name, report, size):
        try:
            self.results[name] = self.raw.get_feature(report, size).hex(" ")
        except OSError as error:
            self.results[name] = f"error: {error}"
        self.say(f"   {name}: {self.results[name]}")

    def settle(self):
        """Wait until the wheel stands still (at most 3 seconds) and return its position."""
        last, still = self.position(), 0
        for _ in range(30):
            time.sleep(0.1)
            now = self.position()
            still = still + 1 if abs(now - last) < 3 else 0
            last = now
            if still == 3:
                break
        return last

    def attempt(self, name, push, release=None):
        """Call push(strength) with rising strength both ways until the wheel moves."""
        moved = {}
        try:
            for sign in (1, -1):
                origin = self.settle()
                for strength in range(STEP, LIMIT + 1, STEP):
                    push(sign * strength)
                    time.sleep(PULSE)
                    distance = self.position() - origin
                    if abs(distance) >= MOVED:
                        moved["+" if sign > 0 else "-"] = {"strength": strength, "steps": distance}
                        break
                (release or self.release)()
                time.sleep(0.5)
        except OSError as error:
            moved = {"error": str(error)}
        finally:
            self.release()
        self.results[name] = moved or "no movement"
        self.say(f"   {name}: {self.results[name]}")

    def direct(self, strength):
        self.raw.output(0x40, 0x80 + strength, 0x80, 0, 0)

    def direct_second(self, strength):
        self.raw.output(0x40, 0x80, 0x80 + strength, 0, 0)

    def allocate(self, kind):
        self.raw.set_feature(0x85, kind)
        answer = self.raw.get_feature(0x86, 3)
        self.say(f"   slot for effect type {kind}: {answer.hex(' ')}")
        if len(answer) < 3 or answer[2] != 1:
            raise OSError(f"wheel refused the effect: {answer.hex(' ')}")
        self.block = answer[1]

    def constant(self, name):
        started = []

        def push(strength):
            if not started:
                self.allocate(CONSTANT)
                self.raw.output(0x41, self.block, 0x7F)
            self.raw.output(0x45, self.block, strength & 0xFF)
            self.raw.output(0x4A, self.block, START)
            started.append(True)

        self.attempt(name, push, lambda: self.raw.output(0x4A, self.block, STOP))
        self.free()

    def free(self):
        if self.block:
            try:
                self.raw.set_feature(0x87, self.block)
            except OSError as error:
                self.say(f"   (freeing the slot failed: {error})")
        self.block = None

    def run(self):
        try:
            self.say("\nSettings stored in the wheel")
            self.read("state before", 0x88, 3)
            self.read("feature 0x81", 0x81, 5)
            self.read("feature 0x82", 0x82, 3)

            self.say("\nDirect force, the message the Linux driver uses")
            self.attempt("direct byte 1", self.direct)
            self.say("\nEffect stored in the wheel")
            self.constant("stored effect")

            self.say("\nThe same after switching the motor on")
            self.raw.output(0x4B, ENABLE_MOTOR)
            self.read("state after switching on", 0x88, 3)
            self.attempt("on, direct byte 1", self.direct)
            self.raw.output(0x4B, ENABLE_MOTOR)
            self.constant("on, stored effect")

            self.say("\nSecond axis of the direct message")
            self.raw.output(0x4B, ENABLE_MOTOR)
            self.attempt("on, direct byte 2", self.direct_second)
        finally:
            self.release()
            self.free()
        return self.results


def run(event_path, output):
    if os.geteuid() != 0:
        print("This needs root: sudo ./bin/t100 ffb-probe")
        return 1
    path = find_hidraw()
    if not path:
        print("No T100 found.")
        return 1
    print("""This searches for the messages that make the motor move. Takes up to a minute.

  - The wheel must be fastened, centered, and connected to mains power.
  - If the light on the wheel blinks, press F once. If it keeps blinking, continue anyway.
  - Hands off: the wheel may suddenly turn, at up to 60% strength.
  - Ctrl+C releases the motor at any moment.
""")
    if input('Type "ready" to start: ').strip().lower() != "ready":
        print("Cancelled, nothing was sent to the wheel.")
        return 1
    raw = Raw(path)
    try:
        with evdev.Device(event_path) as dev:
            probe = Probe(raw, lambda: dev.absinfo(evdev.ABS_X)["value"])
            results = probe.run()
    finally:
        raw.close()
    os.makedirs(os.path.dirname(output), exist_ok=True)
    with open(output, "w") as f:
        json.dump(results, f, indent=2)
        f.write("\n")
    if "SUDO_UID" in os.environ:
        os.chown(output, int(os.environ["SUDO_UID"]), int(os.environ["SUDO_GID"]))
    print(f"\nFinished, the motor is released. Results saved to {output}")
    return 0
