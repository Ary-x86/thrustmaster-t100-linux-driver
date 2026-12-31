"""Force feedback of a USB HID device (usage page 0x0F, "PID").

Windows games, and Wine for them, control a wheel with these messages. This module
describes such a wheel and turns the messages into Linux force feedback effects.
The layout is the one Wine uses for its own virtual devices.
"""
import struct

from . import ff

# Output reports
DEVICE_CONTROL, DEVICE_GAIN, OPERATION, EFFECT, PERIODIC, ENVELOPE, CONDITION, CONSTANT, RAMP = range(1, 10)
STATE = 2  # input report

FORMATS = {DEVICE_CONTROL: "<B", DEVICE_GAIN: "<B", OPERATION: "<BBB", EFFECT: "<BBHHHHBBBHH",
           PERIODIC: "<BHhHH", ENVELOPE: "<BHHHH", CONDITION: "<BBhhhHHH", CONSTANT: "<Bh", RAMP: "<Bhh"}

ENABLE, DISABLE, STOP_ALL, RESET, PAUSE, CONTINUE = range(1, 7)
START, START_SOLO, STOP = range(1, 4)
PAUSED, ENABLED, PLAYING = 1, 2, 4

FOREVER = 0xFFFF
CIRCLE = 36000  # directions and phases are in hundredths of a degree

# Linux effect -> usage of the effect type
WAVES = {ff.FF_SQUARE: 0x30, ff.FF_SINE: 0x31, ff.FF_TRIANGLE: 0x32, ff.FF_SAW_UP: 0x33, ff.FF_SAW_DOWN: 0x34}
CONDITIONS = {ff.FF_SPRING: 0x40, ff.FF_DAMPER: 0x41, ff.FF_INERTIA: 0x42, ff.FF_FRICTION: 0x43}
TYPES = {ff.FF_CONSTANT: 0x26, ff.FF_RAMP: 0x27, **WAVES, **CONDITIONS}


def _item(tag, value, signed=True):
    """Encode one item of a report descriptor with the smallest size that fits."""
    for code, size in ((1, 1), (2, 2), (3, 4)):
        try:
            return bytes([tag | code]) + value.to_bytes(size, "little", signed=signed)
        except OverflowError:
            continue
    raise ValueError(value)


def page(number): return _item(0x04, number, False)
def usage(*numbers): return b"".join(_item(0x08, n, False) for n in numbers)
def logical(low, high): return _item(0x14, low) + _item(0x24, high)
def physical(low, high): return _item(0x34, low) + _item(0x44, high)
def unit(exponent, kind): return _item(0x54, exponent) + _item(0x64, kind, False)
def fields(size, count): return _item(0x74, size, False) + _item(0x94, count, False)
def report_id(number): return _item(0x84, number, False)
def data_in(flags=2): return _item(0x80, flags, False)
def data_out(flags=2): return _item(0x90, flags, False)
def group(kind, *content): return _item(0xA0, kind, False) + b"".join(content) + b"\xc0"


PHYSICAL, APPLICATION, LOGICAL = 0, 1, 2
NO_UNIT, ANGLE, MILLISECONDS = unit(0, 0), unit(-2, 0x14), unit(-3, 0x1003)
FORCE = physical(-10000, 10000)
NO_RANGE = physical(0, 0)
INDEX = usage(0x22) + logical(0, 0x7F) + fields(8, 1) + data_out()


def supported_types(effects):
    """The effect types to offer for a set of Linux effect bits, in a fixed order."""
    return [kind for kind in TYPES if kind in effects and (kind not in WAVES or ff.FF_PERIODIC in effects)]


def descriptor(types, axes, button_count):
    """Describe the force feedback part. axes are the usages of the two force axes."""
    signed, unsigned = logical(-0x8000, 0x7FFF), logical(0, 0x7FFF)
    parts = [
        page(0x0F),
        group(LOGICAL, report_id(DEVICE_CONTROL), usage(0x96),
              group(LOGICAL, usage(0x97, 0x98, 0x99, 0x9A, 0x9B, 0x9C), logical(1, 6), fields(8, 1), data_out(0))),
        group(LOGICAL, report_id(DEVICE_GAIN), usage(0x7E), logical(0, 100), physical(0, 10000),
              fields(8, 1), data_out(), NO_RANGE),
        group(LOGICAL, report_id(OPERATION), INDEX, usage(0x78),
              group(LOGICAL, usage(0x79, 0x7A, 0x7B), logical(1, 3), fields(8, 1), data_out(0)),
              usage(0x7C), logical(0, 0xFF), fields(8, 1), data_out()),
        group(LOGICAL, report_id(EFFECT), INDEX, usage(0x25),
              group(LOGICAL, usage(*(TYPES[t] for t in types)), logical(1, len(types)), fields(8, 1), data_out(0)),
              usage(0x50, 0x54, 0x51, 0xA7), MILLISECONDS, unsigned, fields(16, 4), data_out(), NO_UNIT,
              usage(0x52), logical(0, 100), fields(8, 1), data_out(0x42),
              usage(0x53), logical(0, button_count), fields(8, 1), data_out(0x42),
              usage(0x55), group(LOGICAL, usage(*axes), logical(0, 1), fields(1, 2), data_out()),
              usage(0x56), fields(1, 1), data_out(), fields(1, 5), data_out(3),
              usage(0x57), group(LOGICAL, usage(0x0A0001, 0x0A0002), ANGLE, logical(0, 35900),
                                 fields(16, 2), data_out()), NO_UNIT),
    ]
    names = [0x95, 0x7D, 0x77, 0x21]
    parts[1:] = [usage(name) + part for name, part in zip(names, parts[1:])]

    if any(t in WAVES for t in types):
        parts.append(usage(0x6E) + group(
            LOGICAL, report_id(PERIODIC), INDEX,
            usage(0x70), unsigned, physical(0, 10000), fields(16, 1), data_out(), NO_RANGE,
            usage(0x6F), signed, FORCE, data_out(), NO_RANGE,
            usage(0x71), ANGLE, logical(0, 35900), data_out(),
            usage(0x72), MILLISECONDS, unsigned, data_out(), NO_UNIT))
    if any(t not in CONDITIONS for t in types):
        parts.append(usage(0x5A) + group(
            LOGICAL, report_id(ENVELOPE), INDEX,
            usage(0x5B, 0x5D), unsigned, physical(0, 10000), fields(16, 2), data_out(), NO_RANGE,
            usage(0x5C, 0x5E), MILLISECONDS, unsigned, data_out(), NO_UNIT))
    if any(t in CONDITIONS for t in types):
        parts.append(usage(0x5F) + group(
            LOGICAL, report_id(CONDITION), INDEX,
            usage(0x23), logical(0, 1), fields(8, 1), data_out(),
            usage(0x60, 0x61, 0x62), signed, FORCE, fields(16, 3), data_out(), NO_RANGE,
            usage(0x63, 0x64, 0x65), logical(0, 0xFFFF), physical(0, 10000), data_out(), NO_RANGE))
    if ff.FF_CONSTANT in types:
        parts.append(usage(0x73) + group(
            LOGICAL, report_id(CONSTANT), INDEX,
            usage(0x70), signed, FORCE, fields(16, 1), data_out(), NO_RANGE))
    if ff.FF_RAMP in types:
        parts.append(usage(0x74) + group(
            LOGICAL, report_id(RAMP), INDEX,
            usage(0x75, 0x76), signed, FORCE, fields(16, 2), data_out(), NO_RANGE))
    parts.append(usage(0x92) + group(
        LOGICAL, report_id(STATE), usage(0x9F, 0xA0, 0x94), logical(0, 1), fields(1, 8), data_in(),
        usage(0x22), logical(0, 0x7F), fields(8, 1), data_in()))
    return b"".join(parts)


def _turn(angle):
    return angle * 0x10000 // CIRCLE & 0xFFFF


class Effect:
    """Everything the game has said about one effect."""

    def __init__(self):
        self.kind = None
        self.length = self.delay = self.direction = 0
        self.gain = 100
        self.level = 0
        self.ramp = (0, 0)
        self.periodic = (0, 0, 0, 0)         # magnitude, offset, phase, period
        self.envelope = (0, 0, 0, 0)         # attack level, fade level, attack time, fade time
        self.condition = (0, 0, 0, 0, 0, 0)  # center, coefficients, saturations, dead band

    def _scale(self, value):
        return int(value * self.gain / 100)

    def pack(self, effect_id):
        """Return it as struct ff_effect."""
        attack_level, fade_level, attack, fade = self.envelope
        envelope = struct.pack("4H", attack, self._scale(attack_level), fade, self._scale(fade_level))
        kind = self.kind
        if kind == ff.FF_CONSTANT:
            body = struct.pack("h", self._scale(self.level)) + envelope
        elif kind == ff.FF_RAMP:
            body = struct.pack("2h", *map(self._scale, self.ramp)) + envelope
        elif kind in WAVES:
            magnitude, offset, phase, period = self.periodic
            body = struct.pack("2H2hH", kind, period, min(self._scale(magnitude), 0x7FFF),
                               self._scale(offset), _turn(phase)) + envelope
            kind = ff.FF_PERIODIC
        else:
            center, right, left, right_limit, left_limit, dead_band = self.condition
            body = struct.pack("2H2hHh", right_limit, left_limit, self._scale(right), self._scale(left),
                               dead_band, center)
        length = 0 if self.length == FOREVER else min(max(self.length, 1), 0x7FFF)
        head = ff.HEAD.pack(kind, effect_id, _turn(self.direction), 0, 0, length, min(self.delay, 0x7FFF))
        return bytearray((head + body).ljust(ff.SIZE, b"\0"))


class Forces:
    """Turns the messages of a game into calls on a Linux force feedback device.

    device needs upload(effect) -> id, erase(id) and write(code, value). notify(flags, index)
    is called when the state of an effect changes.
    """

    def __init__(self, device, types, notify=lambda flags, index: None):
        self.device, self.types, self.notify = device, types, notify
        self.effects, self.ids = {}, {}
        self.gain, self.enabled, self.paused = 100, True, False

    def flags(self):
        return PAUSED * self.paused | ENABLED * self.enabled

    def reset(self):
        """Stop and forget everything."""
        for index in list(self.ids):
            self._erase(index)
        self.effects.clear()

    def report(self, data):
        """Handle one output report, including its ID."""
        layout = FORMATS.get(data[0]) if data else None
        if not layout or len(data) <= struct.calcsize(layout):
            return
        kind, values = data[0], struct.unpack_from(layout, data, 1)
        if kind == DEVICE_CONTROL:
            self._control(values[0])
        elif kind == DEVICE_GAIN:
            self.gain = min(values[0], 100)
            self._send_gain()
        elif kind == OPERATION:
            self._operation(*values)
        else:
            self._update(kind, *values)

    def _send_gain(self):
        percent = self.gain if self.enabled and not self.paused else 0
        self.device.write(ff.FF_GAIN, percent * 0xFFFF // 100)

    def _control(self, action):
        if action in (ENABLE, DISABLE):
            self.enabled = action == ENABLE
        elif action in (PAUSE, CONTINUE):
            self.paused = action == PAUSE
        elif action == STOP_ALL:
            for real_id in self.ids.values():
                self.device.write(real_id, 0)
        elif action == RESET:
            self.reset()
            self.enabled, self.paused = True, False
        if action != STOP_ALL:
            self._send_gain()

    def _operation(self, index, action, loops):
        if index not in self.ids:
            return
        if action == START_SOLO:
            for other, real_id in self.ids.items():
                if other != index:
                    self.device.write(real_id, 0)
        if action in (START, START_SOLO):
            self.device.write(self.ids[index], 0x7FFFFFFF if loops == 0xFF else max(loops, 1))
            self.notify(self.flags() | PLAYING, index)
        elif action == STOP:
            self.device.write(self.ids[index], 0)
            self.notify(self.flags(), index)

    def _update(self, report, index, *values):
        effect = self.effects.setdefault(index, Effect())
        if report == EFFECT:
            number, effect.length, _, _, effect.delay, gain, _, _, effect.direction, _ = values
            effect.gain = min(gain, 100)
            kind = self.types[number - 1] if 1 <= number <= len(self.types) else None
            if kind != effect.kind:
                self._erase(index)
                effect.kind = kind
        elif report == PERIODIC:
            effect.periodic = values
        elif report == ENVELOPE:
            effect.envelope = values
        elif report == CONDITION:
            if values[0]:  # belongs to the second axis, which a wheel does not have
                return
            effect.condition = values[1:]
        elif report == CONSTANT:
            effect.level, = values
        elif report == RAMP:
            effect.ramp = values
        if effect.kind is None:
            return
        new = index not in self.ids
        try:
            self.ids[index] = self.device.upload(effect.pack(self.ids.get(index, -1)))
        except OSError as error:
            print(f"The wheel refused an effect: {error}", flush=True)
            return
        if new:
            self.notify(self.flags(), index)

    def _erase(self, index):
        if index in self.ids:
            self.device.erase(self.ids.pop(index))
