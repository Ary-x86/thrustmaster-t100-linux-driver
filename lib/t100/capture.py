"""Guided recording of what each control on the wheel sends."""
import json
import os
import select
import sys
import time

from . import evdev

BUTTONS = [
    ("LeftPaddle", "LEFT paddle behind the wheel"),
    ("RightPaddle", "RIGHT paddle behind the wheel"),
    ("Cross", "CROSS button (X)"),
    ("Circle", "CIRCLE button (O)"),
    ("Square", "SQUARE button"),
    ("Triangle", "TRIANGLE button"),
    ("L2", "L2 button"),
    ("R2", "R2 button"),
    ("L3", "L3 button"),
    ("R3", "R3 button"),
    ("Select", "SE / SELECT button"),
    ("Start", "ST / START button"),
    ("PS", "PS button"),
    ("Force", "F (force) button"),
]
HATS = [("Up", "UP"), ("Right", "RIGHT"), ("Down", "DOWN"), ("Left", "LEFT")]
ANALOG = (evdev.ABS_X, evdev.ABS_Y, evdev.ABS_Z, evdev.ABS_RZ)


def _stdin_line():
    """Return True if the user pressed Enter."""
    if select.select([sys.stdin], [], [], 0)[0]:
        sys.stdin.readline()
        return True
    return False


def analog_values(dev):
    axes = dev.axes()
    return {evdev.ABS_NAMES[a]: axes[a]["value"] for a in ANALOG if a in axes}


def pressed_pedal(rest, held, ranges):
    """Return (axis, rest value, held value) for the non-steering axis that moved most."""
    def travel(axis):
        low, high = ranges[axis]
        return abs(held[axis] - rest[axis]) / (high - low)

    axis = max((a for a in rest if a != "X"), key=travel)
    if travel(axis) < 0.2:
        return None
    return {"axis": axis, "rest": rest[axis], "pressed": held[axis]}


def pedal_mode(gas, brake):
    """Tell separate pedal axes from the combined single-axis mode."""
    if not gas or not brake:
        return "unknown"
    return "combined" if gas["axis"] == brake["axis"] else "separate"


def _hold(dev, text):
    input(f"\n  {text}\n  Keep holding it there and press Enter on the keyboard... ")
    time.sleep(0.1)
    dev.drain()
    return analog_values(dev)


def _wait_for_control(dev, text):
    """Wait for a button or D-pad press. Enter skips."""
    print(f"  {text:<34}", end="", flush=True)
    dev.drain()
    while True:
        if _stdin_line():
            print("  skipped")
            return None
        for ev_type, code, value in dev.read(0.05):
            if ev_type == evdev.EV_KEY and value == 1:
                number = evdev.button_number(code)
                print(f"  button {number}")
                return {"button": number, "code": code}
            if ev_type == evdev.EV_ABS and code in (evdev.ABS_HAT0X, evdev.ABS_HAT0Y) and value:
                print(f"  D-pad {evdev.ABS_NAMES[code]} {value:+d}")
                return {"hat": evdev.ABS_NAMES[code], "value": value}


def run(path, output):
    with evdev.Device(path) as dev:
        ranges = {evdev.ABS_NAMES[a]: (i["min"], i["max"]) for a, i in dev.axes().items()}
        result = {"device": dev.name, "axes": {evdev.ABS_NAMES[a]: i for a, i in dev.axes().items()}}
        print(f"Recording {dev.name} on {path}\nThis never moves the motor.")

        input("\nPress and release BOTH pedals a few times, then take hands and feet off.\n"
              "Press Enter when nothing is being touched... ")
        dev.drain()
        rest = analog_values(dev)
        left = _hold(dev, "Turn the wheel all the way LEFT.")
        right = _hold(dev, "Turn the wheel all the way RIGHT.")
        gas = pressed_pedal(rest, _hold(dev, "Press the GAS pedal (right) fully."), ranges)
        brake = pressed_pedal(rest, _hold(dev, "Press the BRAKE pedal (left) fully."), ranges)
        mode = pedal_mode(gas, brake)
        result.update(rest=rest, left=left, right=right, gas=gas, brake=brake, pedal_mode=mode)
        print(f"\n  Steering {left['X']} to {right['X']}, pedals: {mode}")
        if mode == "combined":
            print("  Both pedals share one axis. Press and release both pedals together with the\n"
                  "  F button until the pedal light is RED, then run this again.")

        print("\nNow press each control once. Press Enter to skip one your wheel does not have.\n")
        result["buttons"] = {key: _wait_for_control(dev, text) for key, text in BUTTONS}
        result["dpad"] = {key: _wait_for_control(dev, f"D-pad {text}") for key, text in HATS}

    os.makedirs(os.path.dirname(output) or ".", exist_ok=True)
    with open(output, "w") as f:
        json.dump(result, f, indent=2)
        f.write("\n")
    print(f"\nSaved to {output}")
    return 0 if mode == "separate" else 1


def monitor(path):
    """Show live values until interrupted."""
    with evdev.Device(path) as dev:
        print(f"{dev.name} on {path}. Press Ctrl+C to stop.")
        try:
            while True:
                values = "  ".join(f"{n}={v:>5}" for n, v in analog_values(dev).items())
                hats = f"{dev.absinfo(evdev.ABS_HAT0X)['value']:+d},{dev.absinfo(evdev.ABS_HAT0Y)['value']:+d}"
                buttons = sorted(filter(None, map(evdev.button_number, dev.pressed())))
                print(f"\r{values}  D-pad={hats}  buttons={buttons or '-'}\033[K", end="", flush=True)
                time.sleep(0.03)
        except KeyboardInterrupt:
            print()
    return 0
