"""Guided force feedback test on the real wheel."""
import time

from . import evdev, ff

MAX_STRENGTH = 60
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


def _pulse(dev, player, level, seconds=0.4):
    """Push briefly and return how far the wheel turned."""
    before = _position(dev)
    effect = player.play(ff.constant(level, length=int(seconds * 1000)))
    time.sleep(seconds)
    moved = _position(dev) - before
    player.stop(effect)
    time.sleep(0.8)
    return moved


def _side(moved):
    if abs(moved) < 5:
        return "did not move"
    return f"turned {'right' if moved > 0 else 'left'} by {abs(moved)} steps"


def run(path, strength):
    if not 1 <= strength <= MAX_STRENGTH:
        print(f"Choose a strength from 1 to {MAX_STRENGTH} percent.")
        return 2
    floor, limit = driver_range()
    strength = min(strength, limit)
    level = level_for(strength, floor, limit)
    print(f"""This test makes the motor turn the wheel at {strength}% of its full strength.

  - The wheel must be fastened to a desk.
  - Mains power must be connected.
  - The light on the wheel must not blink. If it does, press F once.
  - Turn the wheel to the middle, then keep hands, sleeves and cables away.
  - Ctrl+C stops the motor at any moment.
""")
    if input('Type "ready" to start: ').strip().lower() != "ready":
        print("Cancelled, nothing was sent to the wheel.")
        return 1

    with evdev.Device(path, write=True) as dev, ff.Player(dev) as player:
        supported = dev.bits(evdev.EV_FF, 16)
        player._write(ff.FF_GAIN, 0xFFFF)

        print("\n1. Short push one way...")
        first = _pulse(dev, player, level)
        print(f"   The wheel {_side(first)}.")
        print("2. Short push the other way...")
        second = _pulse(dev, player, -level)
        print(f"   The wheel {_side(second)}.")

        if ff.FF_PERIODIC in supported:
            input("3. Vibration for 2 seconds. Press Enter to feel it... ")
            effect = player.play(ff.sine(level, period=60))
            time.sleep(2)
            player.stop(effect)
        if ff.FF_SPRING in supported:
            input("4. Spring for 10 seconds: turn the wheel gently, it should pull back to the middle.\n"
                  "   If it pushes AWAY from the middle, press Ctrl+C. Press Enter to start... ")
            effect = player.play(ff.spring(strength / limit))
            time.sleep(10)
            player.stop(effect)

    print()
    if abs(first) < 5 and abs(second) < 5:
        print("The motor did not move the wheel. Check mains power, or try a higher --strength.")
        return 1
    if first < 0 < second:
        print("Force feedback works and the direction is right.")
        return 0
    if second < 0 < first:
        print("Force feedback works, but left and right are swapped.\n"
              "Turn on the 'invert force feedback' option in your game.")
        return 0
    print("The wheel moved, but not clearly both ways. Center it and try again.")
    return 1
