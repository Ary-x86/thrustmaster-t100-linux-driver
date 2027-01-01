# Development

## Parts

| Folder | Content |
|---|---|
| `bin/`, `lib/t100/` | the `t100` command, plain Python without packages |
| `kernel/` | replacement for the kernel's `hid-tmff` module. Devices other than the T100 behave as before |
| `udev/` | removes the dead zone, allows the bridge, starts the service |
| `systemd/` | keeps the wheel awake, see [usb-protocol.md](usb-protocol.md) |
| `profiles/` | which axis and button is which |

The game profiles are generated from the files on your own disk, so this project contains no game files.

## Bridge for City Car Driving 2.0

Proton describes every axis as -32768 to 32767 and the game drops everything below 0. The bridge creates a
complete virtual HID device whose axes start at 0 (`uhid.py`), which Proton passes on unchanged. `bridge.py` copies
the input to it, `pid.py` translates the force feedback of the game for the real wheel.

It needs access to `/dev/uhid`, so the udev rule lets programs of the logged-in user create virtual input devices.
Steam's own rules for `/dev/uinput` already allow the same.

## Tests

```bash
python3 -m unittest discover -s tests   # no wheel needed, the bridge tests need ./install.sh
tests/vm/run.sh                         # the kernel module in a virtual machine, needs qemu
./bin/t100 simulate --ffb extended      # a simulated wheel that prints what a game asks for
```

None of them moves a real wheel.

Running `make` in `kernel/` only works if the path has no spaces. `install.sh` is not affected.
