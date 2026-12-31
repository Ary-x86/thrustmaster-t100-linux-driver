"""Command line interface."""
import argparse
import os
import subprocess
import sys

from . import __version__, bridge, capture, ccd, config, doctor, evdev, ffbtest, probe, steam, virtual

CAPTURE = os.path.join(config.REPO, "captures", "wheel.json")


def wheel_path(args):
    if args.device:
        return args.device
    wheels = evdev.find_wheels()
    if not wheels:
        sys.exit("No T100 found. Connect the pedals, then power, then USB last, "
                 "and check that lsusb shows 044f:b65a.")
    return wheels[0]


def mapping_for(args):
    """Prefer an explicit capture, then the user's own, then the shipped mapping."""
    path = getattr(args, "capture", None) or (CAPTURE if os.path.exists(CAPTURE) else None)
    return ccd.load_mapping(path)


def install_profiles(args, settings):
    mapping, record, found = mapping_for(args), ccd.Record(), False
    if not mapping["buttons"]:
        raise ccd.ProfileError("No button mapping yet. Run: t100 capture")
    for number, name, folder in ccd.games(settings):
        if not folder:
            print(f"{name}: not installed, skipped")
            continue
        found = True
        for path in ccd.install(folder, ccd.build(number, folder, mapping), record):
            print(f"{name}: wrote {path}")
    if not found:
        raise ccd.ProfileError("No game found. Set CCD1_DIR or CCD2_DIR in .env")
        if number == 2:
            print(f"{name}: needs this in Steam > Properties > Launch options, on one line:\n"
                  f"    {steam.bridge_option()}")
    print("\nNow select the 'Thrustmaster T100' profile in the game's control settings.")
    return 0


def remove_profiles():
    for path, result in ccd.remove(ccd.Record()):
        print(f"{result}: {path}")
    return 0


def launch(args, settings):
    command, extra = steam.launch_command(args.game, settings, args.wine)
    print("Starting:", " ".join(command))
    subprocess.Popen(command, env={**os.environ, **extra}, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="t100", description="Thrustmaster T100 tools for Linux")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--device", help="use this /dev/input/eventN instead of searching")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("monitor", help="show live wheel, pedal and button values")
    cap = commands.add_parser("capture", help="record what each control sends (guided)")
    cap.add_argument("-o", "--output", default=CAPTURE)
    commands.add_parser("doctor", help="check wheel, driver and game profiles")

    games = commands.add_parser("ccd", help="City Car Driving profiles")
    games.add_argument("action", choices=("install", "remove"))
    games.add_argument("--capture", help="use this recording instead of captures/wheel.json")

    start = commands.add_parser("launch", help="start City Car Driving 1 or 2")
    start.add_argument("game", type=int, choices=(1, 2))
    start.add_argument("--wine", action="store_true", help="start with plain Wine instead of Steam")

    test = commands.add_parser("ffb-test", help="guided force feedback test, moves the wheel")
    test.add_argument("--strength", type=int, default=20, help="percent, default 20, at most 60")

    commands.add_parser("ffb-probe", help="find out which messages move the motor (root, moves the wheel)")

    relay = commands.add_parser("bridge", help="run City Car Driving 2.0 with working steering and pedals")
    relay.add_argument("run", nargs=argparse.REMAINDER, metavar="-- command",
                       help="the game to start, in Steam's launch options: %%command%%")

    simulate = commands.add_parser("simulate", help="connect a simulated wheel and show force feedback requests")
    simulate.add_argument("--ffb", choices=virtual.DRIVERS, default="stock")
    simulate.add_argument("--log", help="also append requests to this file")

    args = parser.parse_args(argv)
    settings = config.load()
    try:
        if args.command == "doctor":
            return doctor.run(settings, mapping_for(args))
        if args.command == "ccd":
            return install_profiles(args, settings) if args.action == "install" else remove_profiles()
        if args.command == "launch":
            return launch(args, settings)
        if args.command == "ffb-test":
            return ffbtest.run(wheel_path(args), args.strength, os.path.join(config.REPO, "captures", "ffb-test.json"))
        if args.command == "ffb-probe":
            return probe.run(wheel_path(args), os.path.join(config.REPO, "captures", "ffb-probe.json"))
        if args.command == "bridge":
            return bridge.run(args.device, args.run[1:] if args.run[:1] == ["--"] else args.run)
        if args.command == "simulate":
            return virtual.run(args.ffb, args.log)
        if args.command == "monitor":
            return capture.monitor(wheel_path(args))
        if args.command == "capture":
            return capture.run(wheel_path(args), args.output)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except (ccd.ProfileError, FileNotFoundError) as error:
        sys.exit(str(error))
    except PermissionError as error:
        sys.exit(f"No permission to open {error.filename}. Log out and back in, or replug the wheel.")
    return 2
