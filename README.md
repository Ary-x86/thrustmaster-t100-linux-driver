# Thrustmaster T100 on Linux

Makes the **Thrustmaster T100** racing wheel work on Linux: steering, pedals, buttons and
(experimental) force feedback. Includes profiles for **City Car Driving 1** and
**City Car Driving 2.0**, through Steam/Proton or plain Wine.

The T100 calls itself `F430 Force Feedback` on USB (`044f:b65a`), so a search for "T100" finds
nothing. Check with `lsusb | grep 044f:b65a`. Other wheels are not supported, see [Credits](#credits)
for projects that cover the T150, TMX and T300.

| | Without this project | With it |
|---|---|---|
| Steering, pedals, buttons | work, but 12% of the steering is a dead zone | work, no dead zone |
| City Car Driving 1 | no T100 profile | profile included |
| City Car Driving 2.0 | no T100 profile, cannot steer left, only half gas and brake | profile and bridge included |
| Force feedback | constant force only, weak forces get lost | constant, vibration, spring, friction compensated |

**Status:** tested on Arch Linux (kernel 7.3) with Proton 11. Both games were driven with a simulated wheel:
steering, pedals, buttons and the direction of the forces are correct. On a real T100, inputs, motor direction
and vibration were tested with an earlier version of the force feedback module. Reports from real driving are welcome.

## Quick start

You need Python 3.8 or newer. No Python packages are required.

**1. Connect the wheel in this order:** pedals into the wheel, then the wheel's power cable into the
wall socket, then USB directly into the PC. The wheel turns by itself for a moment.

**2. Check the light on the wheel.** It has to be **red** (separate pedals). If it is green, press both
pedals and the **F** button together, then let go. Blinking means that the wheel centers itself. Press **F**
once to turn that off for games with force feedback. F does nothing before the installation.

**3. Install:**

```bash
git clone https://github.com/Ary-x86/thrustmaster-t100-linux-driver.git
cd thrustmaster-t100-linux-driver
./install.sh                      # steering, pedals and buttons
./install.sh --experimental-ffb   # the same plus better force feedback
./bin/t100 ccd install            # add the T100 profile to both games
./bin/t100 doctor                 # check everything
```

Then unplug USB and plug it in again. The wheel turns left and right and stops in the middle. Hands off until then.

`--experimental-ffb` needs `dkms` and the headers of your kernel (Arch: `dkms linux-headers`,
Debian/Ubuntu: `dkms linux-headers-generic`, Fedora: `dkms kernel-devel`). With Secure Boot you also
have to enroll the DKMS key.

**4. Set up the game**, see below.

> **Fasten the wheel to a desk before using force feedback.** The motor is strong enough to throw a
> loose wheel off the table. Keep your fingers out of the spokes.

## City Car Driving 1

1. Start the game, then **Settings → Controls → Control unit: Steering wheel**. The profile
   *Thrustmaster T100* is selected automatically. Press **apply**.
2. Force feedback is off by default: **Settings → Controls → advanced settings → Group: Feedback →
   Switched on**, go back and press **apply**.
3. Press each pedal once after every start. Until then the game thinks they are half pressed.

## City Car Driving 2.0

Proton reports every axis as -32768 to 32767, and this game drops all negative values. Without help it
cannot steer left and never gets more than half gas or brake. `t100 bridge` fixes that: it creates a virtual
wheel whose axes start at 0, copies your input to it and passes the force feedback back. It only runs while
the game runs.

1. In Steam, right-click the game → **Properties → Launch options** and enter the line that
   `./bin/t100 ccd install` prints. It looks like this:

   ```
   "/path/to/thrustmaster-t100-linux-driver/bin/t100" bridge -- %command%
   ```
2. Start the game, then **Settings → Controls → Device: Steering wheel → Preset: Thrustmaster T100 →
   Apply**. Force feedback is already on.
3. Press each pedal once.
4. To drive off with an automatic: hold the brake, hold **Square** for two seconds until the engine runs, press
   the right paddle until the display shows **D1**, release the parking brake with **Cross**.

The game needs a lot of memory: about 8 GB with medium to high graphics settings, about 6.5 GB with the lowest. With 16 GB,
close other programs first. If the game suddenly disappears while loading, the system probably ran out of memory.

Do not use the bridge for City Car Driving 1, it does not have this problem.

## Controls

| Wheel | City Car Driving 1 |
|---|---|
| Right / left paddle | next / previous gear |
| L3 | clutch (the T100 has no clutch pedal) |
| Square | engine |
| Cross | parking brake |
| Circle | seat belt |
| Triangle | headlights |
| R3 | high beam |
| L2 / R2 | left / right indicator |
| D-pad | look left, right, back, change camera |

An automatic car is easiest. With a manual one, hold L3 while you change gear. City Car Driving 2.0
has the same paddles, L3, Square, Cross, Circle, Triangle, L2 and R2. Start and Select confirm and go back in
its menus. Everything can be changed in the games' settings.

If your wheel sends other button numbers, run `./bin/t100 capture` and then `./bin/t100 ccd install`.

## Force feedback

```bash
./bin/t100 ffb-test --strength 40   # guided test, the wheel moves
```

The test pushes the wheel both ways, then checks vibration and the spring. After you plug in USB the wheel turns by
itself for a moment: wait until it stands still. The measurements are saved in `captures/ffb-test.json`.

Settings of the experimental module:

| Option | Default | Meaning |
|---|---|---|
| `t100_max_force` | 80 | strongest force, in percent |
| `t100_min_force` | 15 | added to weak forces, because the gears need about 20 to 28% before they move |
| `t100_hw_spring` | Y | offer the spring effect built into the wheel |
| `t100_ff` | Y | `N` gives you the behaviour of the normal kernel driver |

Try a value until the module is reloaded, or keep it:

```bash
echo 60 | sudo tee /sys/module/hid_tmff/parameters/t100_max_force
echo "options hid-tmff t100_max_force=60" | sudo tee /etc/modprobe.d/thrustmaster-t100.conf
```

- Too strong: lower `t100_max_force`. Rattles around the center: lower `t100_min_force`.
- If the light blinks, the wheel's own centering works against the game. The **F** button should turn it off.

## Settings

`cp .env.example .env` and change what you need. It is only used by the `t100` command:

- `STEAM_BIN`: the Steam command for `./bin/t100 launch 1` or `launch 2`.
- `CCD1_DIR`, `CCD2_DIR`: game folders outside Steam.
- `WINE_BIN`, `WINEPREFIX`: for `./bin/t100 launch 1 --wine`. The bridge is used automatically for 2.0.

Plain Wine uses the same driver and profiles, but only Proton 11 has been tested. For 2.0, plain Wine also has
to pass the virtual wheel through. Run this once, with the `WINEPREFIX` of the game:

```bash
wine reg add 'HKLM\System\CurrentControlSet\Services\winebus\Devices\044F/0100' /v Hidraw /t REG_DWORD /d 1
```

Steam as a Flatpak cannot start the bridge, use the normal Steam package.

## Troubleshooting

Start with `./bin/t100 doctor`. `./bin/t100 monitor` shows live values.

| Problem | Try |
|---|---|
| Wheel not found | Connect power before USB, use another USB port, avoid hubs |
| Wheel stops at one side after plugging in, keeps blinking, **F** does nothing | The wheel waits until a program reads from it. `./install.sh` adds a small service that always does, then replug USB |
| Both pedals move one axis | Light is green: press both pedals and **F** together |
| Pedals seem half pressed | Press each one once |
| 2.0 cannot steer left | The launch option is missing |
| 2.0 has no T100 preset | A game update removed it: `./bin/t100 ccd install` |
| Game picks another controller | Unplug it, or select the T100 in the game |
| Game shows an Xbox controller instead | Steam → game → **Properties → Controller → Disable Steam Input** |
| 2.0 does not see the wheel, or `doctor` reports a problem with the bridge | `./install.sh`, then log out and back in |
| No force feedback after a kernel update | `./install.sh --experimental-ffb` again |

## Uninstall

```bash
./bin/t100 ccd remove   # removes only the files this project added to the games
./uninstall.sh          # restores the kernel's own driver
```

Also clear the launch option of 2.0 in Steam.

## For developers

```bash
python3 -m unittest discover -s tests   # no wheel needed, the bridge tests need ./install.sh
tests/vm/run.sh                         # tests the kernel module in a virtual machine (needs qemu)
./bin/t100 simulate --ffb extended      # a simulated wheel that prints what a game asks for
```

- `kernel/`: replacement for the kernel's `hid-tmff`. Other devices behave as before. Running `make` there
  only works if the path has no spaces. `install.sh` is not affected.
- `lib/t100/`: the `t100` command. `bridge.py` connects the real and the virtual wheel, `uhid.py` creates the
  virtual one, `pid.py` translates force feedback, `ccd.py` writes the profiles.
- `udev/`: removes the dead zone and lets the logged-in user create the virtual wheel. This means that your
  programs can create any virtual input device, as Steam's own rules for `/dev/uinput` already allow.
- `docs/usb-protocol.md`: what the wheel sends and understands.

The profiles are generated from the files on your own disk, so no game files are included here.

## Credits

- `hid-tmff` of the Linux kernel by Zinx Verituse and Johann Deneux, the base of the module here
- [t150_driver](https://github.com/scarburato/t150_driver) (T150 and TMX) and
  [hid-tminit](https://github.com/scarburato/hid-tminit), for other Thrustmaster wheels

License: GPL-2.0-or-later. Not affiliated with Thrustmaster or Forward Development.
