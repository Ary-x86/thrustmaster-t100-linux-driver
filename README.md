# Thrustmaster T100 on Linux

Makes the **Thrustmaster T100** racing wheel work on Linux: steering, pedals, buttons and experimental
force feedback. With ready-made profiles for **City Car Driving 1** and **City Car Driving 2.0**, through
Steam/Proton or plain Wine.

On USB the T100 calls itself `F430 Force Feedback` (`044f:b65a`), so a search for "T100" finds nothing.
Check yours with `lsusb | grep 044f:b65a`. Other wheels are not supported, see [Credits](#credits).

| | Without this project | With it |
|---|---|---|
| Plugging in | wheel can stop at one side, keeps blinking, **F** button does nothing | wheel stops in the middle, **F** works |
| Steering | 12% dead zone | no dead zone |
| City Car Driving 1 | no T100 profile | profile included |
| City Car Driving 2.0 | no T100 profile, cannot steer left, only half gas and brake | profile included, full steering, gas and brake |
| Force feedback | constant force only, weak forces get lost | constant, vibration and spring, friction compensated |

### Status

Tested on Arch Linux (kernel 7.3) with Proton 11.

| | Real T100 | Simulated wheel |
|---|---|---|
| Start-up, steering, pedals, buttons | works | works |
| Motor direction and vibration | works | works |
| Driving in City Car Driving 1 | works, force feedback not confirmed yet | works, with force feedback |
| Driving in City Car Driving 2.0 | not tested yet | works, with force feedback |
| Plain Wine | not tested yet | not tested yet |

Reports are welcome, please add the output of `./bin/t100 doctor`.

## Quick start

You need Python 3.8 or newer and no Python packages. Force feedback also needs `dkms` and the headers of your
kernel (Arch: `dkms linux-headers`, Debian/Ubuntu: `dkms linux-headers-generic`, Fedora: `dkms kernel-devel`).
With Secure Boot you have to enroll the DKMS key.

> **Fasten the wheel to a desk before using force feedback.** The motor is strong enough to throw a loose wheel
> off the table. Keep your fingers out of the spokes.

1. **Install.** Leave out `--experimental-ffb` to keep the force feedback of your kernel.

   ```bash
   git clone https://github.com/Ary-x86/thrustmaster-t100-linux-driver.git
   cd thrustmaster-t100-linux-driver
   ./install.sh --experimental-ffb
   ./bin/t100 ccd install            # adds the T100 profile to both games
   ```
2. **Connect the wheel** in this order: pedals into the wheel, the wheel's power cable into the wall socket, USB
   directly into the PC. Hands and feet off: it turns left and right and stops in the middle.
3. **Check the light** on the wheel. It has to be solid red.
   - Blinking: the wheel centers itself, which disturbs force feedback. Press **F** once.
   - Green: the pedals share one axis. Press both pedals and **F** together, then let go.
4. **Press each pedal once.** Until then they count as half pressed.
5. **Check everything:** `./bin/t100 doctor`

## City Car Driving 1

1. Start the game, then **Settings → Controls → Control unit: Steering wheel**. The profile
   *Thrustmaster T100* is selected automatically. Press **apply**.
2. Force feedback is off by default: **Settings → Controls → advanced settings → Group: Feedback →
   Switched on**, go back and press **apply**.
3. Press each pedal once after every start. Until then the game thinks they are half pressed.

## City Car Driving 2.0

Through Proton this game cannot steer left and never gets more than half gas or brake. `t100 bridge` fixes that
with a virtual wheel between the real one and the game. It only runs while the game runs.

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

The game needs a lot of memory: about 8 GB with medium to high graphics settings, about 6.5 GB with the
lowest. If it suddenly disappears while loading, the PC probably ran out of memory. Close other programs first.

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

`./bin/t100 ffb-test --strength 40` is a guided test. The wheel moves: it is pushed both ways, then vibration and
the spring are checked.

| Driver option | Default | Meaning |
|---|---|---|
| `t100_max_force` | 80 | strongest force, in percent. Lower it if the forces are too strong |
| `t100_min_force` | 15 | added to weak forces, because the gears need 20 to 28% to move. Lower it if the wheel rattles around the middle |
| `t100_hw_spring` | Y | offer the spring effect built into the wheel |
| `t100_ff` | Y | `N` gives you the force feedback of the normal kernel driver |

The first line changes a value until you restart the PC, the second one keeps it:

```bash
echo 60 | sudo tee /sys/module/hid_tmff/parameters/t100_max_force
echo "options hid-tmff t100_max_force=60" | sudo tee /etc/modprobe.d/thrustmaster-t100.conf
```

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
| Wheel stops at one side after plugging in, keeps blinking, **F** does nothing | `./install.sh`, then replug USB. The wheel waits until a program reads from it, a small service now always does |
| Both pedals move one axis | Light is green: press both pedals and **F** together |
| Pedals seem half pressed | Press each one once |
| No force feedback in City Car Driving 1 | It is off by default, see [above](#city-car-driving-1) |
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

## More

- [docs/development.md](docs/development.md): how the parts fit together, tests, simulated wheel
- [docs/usb-protocol.md](docs/usb-protocol.md): what the wheel sends and understands

## Credits

- `hid-tmff` of the Linux kernel by Zinx Verituse and Johann Deneux, the base of the module here
- [t150_driver](https://github.com/scarburato/t150_driver) (T150 and TMX) and
  [hid-tminit](https://github.com/scarburato/hid-tminit), for other Thrustmaster wheels

License: GPL-2.0-or-later. Not affiliated with Thrustmaster or Forward Development.
