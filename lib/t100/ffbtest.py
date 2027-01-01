"""Guided force feedback test on the real wheel."""
import json
import os
import time

from . import evdev, ff

MAX_STRENGTH = 60
MIDDLE = 60  # steps. The whole range is 1023.
TURNED = 100  # steps that count as clearly turned
QUARTER = 200  # steps to ask for, a bit less than a real quarter turn
TICK = 0.01
PARAMETERS = "/sys/module/hid_tmff/parameters/"
FADE_IN = 0.02  # the driver raises weaker levels gradually, see t100_shape()


def _parameter(name, default):
    try:
        with open(PARAMETERS + name) as f:
            return max(0, min(int(f.read()), 100))
    except (OSError, ValueError):
        return default


def driver_range():
    """(added force, highest force) of the driver in percent, (0, 100) for the stock driver."""
    limit = _parameter("t100_max_force", 100) or 1
    return min(_parameter("t100_min_force", 0), limit), limit


def level_for(strength, floor, limit):
    """The level to request so that the motor really gets `strength` percent."""
    if strength >= limit:
        return 1.0
    if strength > floor + FADE_IN * (limit - floor):
        return (strength - floor) / (limit - floor)
    return FADE_IN * strength / (floor + FADE_IN * (limit - floor))


def _position(dev):
    return dev.absinfo(evdev.ABS_X)["value"]


def _record(dev, seconds, until=None):
    """Follow the wheel for some time, return its positions."""
    positions = [_position(dev)]
    for _ in range(round(seconds / TICK)):
        time.sleep(TICK)
        positions.append(_position(dev))
        if until and until(positions):
            break
    return positions


def _wait_for_middle(dev):
    """The pushes only mean something when the wheel starts in the middle and does not move by itself."""
    while True:
        for _ in range(10):
            positions = _record(dev, 0.5)
            if max(positions) - min(positions) <= 2:
                break
        else:
            print("   The wheel keeps moving by itself.")
        if abs(positions[-1]) <= MIDDLE:
            return
        input(f"   The wheel is {_place(positions[-1])}. Turn it to the middle, let go and press Enter... ")
        print("   Hands away, the motor starts in a moment.", flush=True)
        time.sleep(1.5)


def _pulse(dev, player, level, seconds=0.4):
    """Push briefly and return the positions of the wheel."""
    _wait_for_middle(dev)
    effect = player.play(ff.constant(level, length=int(seconds * 1000)))
    positions = _record(dev, seconds)
    player.stop(effect)
    return positions


def _place(position):
    if abs(position) < 5:
        return "in the middle"
    return f"{abs(position)} steps {'right' if position > 0 else 'left'} of the middle"


def _side(moved):
    if abs(moved) < 5:
        return "did not move"
    return f"turned {'right' if moved > 0 else 'left'} by {abs(moved)} steps"


def _spring(dev, player, strength, result):
    """Switch the spring on while the wheel is turned and nobody touches it."""
    print("4. Spring. Turn the wheel a quarter turn to the LEFT.", flush=True)
    for _ in range(round(30 / TICK)):
        time.sleep(TICK)
        if _position(dev) <= -QUARTER:
            break
    else:
        return "The spring was not tested, the wheel was not turned far enough."
    print("   Now let go, hands away.", flush=True)
    result["motor off"] = off = _record(dev, 2.5)
    if abs(off[-1]) < TURNED:
        return "The spring was not tested. The wheel centers itself, press F once and try again."
    effect = player.play(ff.spring(strength))
    # Stop early if it pushes the wrong way
    result["spring"] = on = _record(dev, 4, lambda p: abs(p[-1]) > abs(p[0]) + TURNED)
    player.stop(effect)
    print(f"   From {_place(on[0])} to {_place(on[-1])}.")
    if abs(on[-1]) > abs(on[0]) + TURNED:
        return "The spring pushes AWAY from the middle. Please report this."
    if abs(on[-1]) > abs(on[0]) / 2:
        return "The spring does not bring the wheel back to the middle."
    return "The spring works."


def _direction(first, second):
    if abs(first) < 5 and abs(second) < 5:
        return 1, "The motor did not move the wheel. Check its power cable, or try a higher --strength."
    if first < 0 < second:
        return 0, "Force feedback works and the direction is right."
    if second < 0 < first:
        return 0, ("Force feedback works, but left and right are swapped.\n"
                   "Turn on the 'invert force feedback' option in your game.")
    return 1, "The wheel moved, but not clearly both ways. Center it and try again."


def run(path, strength, output=None):
    if not 1 <= strength <= MAX_STRENGTH:
        print(f"Choose a strength from 1 to {MAX_STRENGTH} percent.")
        return 2
    floor, limit = driver_range()
    strength = min(strength, limit)
    level = level_for(strength, floor, limit)
    print(f"""This test makes the motor turn the wheel at {strength}% of its full strength.

  - The wheel must be fastened to a desk.
  - The wheel's power cable must be connected.
  - The light on the wheel must not blink. If it does, press F once.
  - Turn the wheel to the middle, then keep hands, sleeves and cables away.
  - Ctrl+C stops the motor at any moment.
""")
    if input('Type "ready" to start: ').strip().lower() != "ready":
        print("Cancelled, nothing was sent to the wheel.")
        return 1

    result = {"strength": strength, "limits": [floor, limit]}
    with evdev.Device(path, write=True) as dev, ff.Player(dev) as player:
        supported = dev.bits(evdev.EV_FF, 16)
        player._write(ff.FF_GAIN, 0xFFFF)

        moved = []
        for number, name, push in ((1, "one way", level), (2, "the other way", -level)):
            print(f"{number}. Short push {name}...")
            result[f"push {number}"] = positions = _pulse(dev, player, push)
            moved.append(positions[-1] - positions[0])
            print(f"   The wheel {_side(moved[-1])}.")
            time.sleep(0.8)

        if ff.FF_PERIODIC in supported:
            input("3. Vibration for 2 seconds. Press Enter to feel it... ")
            effect = player.play(ff.sine(level, period=60))
            result["vibration"] = _record(dev, 2)
            player.stop(effect)
        spring = _spring(dev, player, strength / limit, result) if ff.FF_SPRING in supported else None

    code, verdict = _direction(*moved)
    print("\n" + "\n".join(filter(None, (verdict, spring))))
    if output:
        result["light"] = input("Is the light on the wheel blinking now? (yes/no) ").strip()
        os.makedirs(os.path.dirname(output), exist_ok=True)
        with open(output, "w") as f:
            json.dump(result, f)
        print(f"Saved the measurements in {output}")
    return code
