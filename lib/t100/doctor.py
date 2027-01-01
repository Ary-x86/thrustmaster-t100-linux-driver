"""Check the whole chain from USB to the game profiles."""
import glob
import os
import shutil
import subprocess

from . import ccd, evdev, ff, steam, uhid

RULES = "/etc/udev/rules.d/70-thrustmaster-t100.rules"
GOOD, NOTE, BAD = "ok", "note", "PROBLEM"


def _read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def usb_present():
    return any(_read(os.path.join(p, "idVendor")) == f"{evdev.VENDOR:04x}" and
               _read(os.path.join(p, "idProduct")) == f"{evdev.PRODUCT:04x}"
               for p in glob.glob("/sys/bus/usb/devices/*"))


def other_joysticks():
    names = []
    for path in glob.glob("/sys/class/input/js*/device"):
        name = _read(os.path.join(path, "name"))
        if _read(os.path.join(path, "id/vendor")) != f"{evdev.VENDOR:04x}" and "mouse" not in name.lower():
            names.append(name)
    return names


def pedal_note(axes):
    """Guess the pedal mode from the resting position."""
    pedals = [axes[a]["value"] for a in (evdev.ABS_Y, evdev.ABS_RZ) if a in axes]
    if any(112 <= value <= 144 for value in pedals):
        return NOTE, ("a pedal axis rests in the middle. Press each pedal once and run this again. If it "
                      "stays, the pedals are combined: press and release both pedals together with the F "
                      "button until the light on the wheel is red")
    return GOOD, "separate"


def check_awake(path):
    """The wheel does not finish its start-up and ignores the F button while nothing reads from it."""
    if not shutil.which("systemctl"):
        return
    unit = f"thrustmaster-t100@{os.path.basename(path)}.service"
    if subprocess.run(["systemctl", "is-active", "--quiet", unit], check=False).returncode == 0:
        yield GOOD, "start-up", "the wheel is kept awake"
    else:
        yield BAD, "start-up", ("nothing keeps the wheel awake. It may stop at one side with a blinking light and "
                                "ignore the F button. Run ./install.sh, then replug USB")


def check_wheel():
    if not usb_present():
        yield BAD, "wheel", ("not found on USB. Connect pedals, then power, then USB last, "
                             "directly to the PC. Try another USB port if it stays missing")
        return
    yield GOOD, "wheel", "connected (044f:b65a)"

    extended = os.path.exists("/sys/module/hid_tmff/parameters/t100_ff")
    if not os.path.isdir("/sys/module/hid_tmff"):
        yield BAD, "driver", "hid-tmff is not loaded. Try: sudo modprobe hid_tmff"
    elif extended:
        limit = _read("/sys/module/hid_tmff/parameters/t100_max_force")
        yield GOOD, "driver", f"hid-tmff with experimental T100 force feedback, limit {limit}%"
        if not os.path.exists("/sys/module/hid_tmff/parameters/t100_min_force"):
            yield NOTE, "driver", "this is an older version. Run: ./install.sh --experimental-ffb"
    else:
        yield GOOD, "driver", "hid-tmff from your kernel (constant force only)"

    wheels = evdev.find_wheels()
    if not wheels:
        yield BAD, "input", "no input device was created, see: journalctl -k | grep -i thrustmaster"
        return
    if len(wheels) > 1:
        yield NOTE, "input", f"{len(wheels)} T100 devices found, a simulated one may be running"
    try:
        with evdev.Device(wheels[0]) as dev:
            axes, effects = dev.axes(), dev.bits(evdev.EV_FF, 16)
    except PermissionError:
        yield BAD, "input", f"no permission for {wheels[0]}. Replug the wheel while logged in"
        return
    yield GOOD, "input", wheels[0]
    yield from check_awake(wheels[0])
    flat = axes[evdev.ABS_X]["flat"]
    if flat:
        yield NOTE, "dead zone", f"{flat} of 512 steps. Run ./install.sh to remove it"
    else:
        yield GOOD, "dead zone", "none"
    level, text = pedal_note(axes)
    yield level, "pedals", text
    names = [ff.NAMES[e] for e in (ff.FF_CONSTANT, ff.FF_PERIODIC, ff.FF_SPRING) if e in effects]
    yield (GOOD if names else BAD), "force feedback", ", ".join(names) or "not offered by the driver"


def check_bridge(name, settings):
    if not os.access(uhid.PATH, os.W_OK) or not os.path.exists(RULES):
        yield BAD, name, "the bridge is not allowed to create its virtual wheel. Run: ./install.sh"
    if any("t100" in option and "bridge" in option
           for option in steam.launch_options(steam.GAMES[2]["appid"], settings)):
        yield GOOD, name, "launch option for the bridge is set"
    else:
        yield NOTE, name, (f"launch option not found. In Steam open Properties > Launch options and enter:\n"
                           f"{'':11}{steam.bridge_option()}\n"
                           f"{'':10}Steam can take a while to save it. Not needed with plain Wine")


def check_games(settings, mapping):
    if not shutil.which(settings["STEAM_BIN"]):
        yield NOTE, "steam", f"'{settings['STEAM_BIN']}' not found, set STEAM_BIN in .env for 't100 launch'"
    for number, name, folder in ccd.games(settings):
        if not folder:
            yield NOTE, name, "not installed"
            continue
        try:
            state = ccd.status(number, folder, mapping)
        except ccd.ProfileError as error:
            yield BAD, name, str(error)
            continue
        if state == "installed":
            yield GOOD, name, "T100 profile installed"
            if number == 2:
                yield from check_bridge(name, settings)
        else:
            yield NOTE, name, f"T100 profile {state}. Run: ./bin/t100 ccd install"


def run(settings, mapping):
    worst = 0
    for level, what, text in [*check_wheel(), *check_games(settings, mapping)]:
        print(f"[{level:^7}] {what}: {text}")
        worst |= level == BAD
    others = other_joysticks()
    if others:
        print(f"[{NOTE:^7}] other game controllers: {', '.join(others)}. "
              "If a game picks the wrong one, choose the T100 in its control settings")
    return worst
