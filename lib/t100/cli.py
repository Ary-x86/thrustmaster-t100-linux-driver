"""Command line interface."""
import argparse
import os
import sys

from . import __version__, capture, evdev

REPO = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))


def wheel_path(args):
    if args.device:
        return args.device
    wheels = evdev.find_wheels()
    if not wheels:
        sys.exit("No T100 found. Connect the pedals, then power, then USB last, "
                 "and check that lsusb shows 044f:b65a.")
    return wheels[0]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="t100", description="Thrustmaster T100 tools for Linux")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--device", help="use this /dev/input/eventN instead of searching")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("monitor", help="show live wheel, pedal and button values")
    cap = commands.add_parser("capture", help="record what each control sends (guided)")
    cap.add_argument("-o", "--output", default=os.path.join(REPO, "captures", "wheel.json"))

    args = parser.parse_args(argv)
    try:
        if args.command == "monitor":
            return capture.monitor(wheel_path(args))
        if args.command == "capture":
            return capture.run(wheel_path(args), args.output)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except PermissionError as error:
        sys.exit(f"No permission to open {error.filename}. Log out and back in, or replug the wheel.")
    return 2
