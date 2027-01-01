# Thrustmaster T100 on Linux

Makes the **Thrustmaster T100** racing wheel work on Linux: steering, pedals, buttons and experimental force
feedback, for **any game** that supports a wheel, native or through Steam/Proton. **City Car Driving 1** and
**City Car Driving 2.0** also get a ready-made T100 profile.

On USB the T100 calls itself `F430 Force Feedback` (`044f:b65a`), so a search for "T100" finds nothing.
Check yours with `lsusb | grep 044f:b65a`. Other wheels are not supported, see [Credits](#credits).

**[Tutorial](#tutorial)** ·
**[City Car Driving 1](#example-city-car-driving-1)** ·
**[City Car Driving 2.0](#example-city-car-driving-20)** ·
**[Troubleshooting](#troubleshooting)**

| | Without this project | With it |
|---|---|---|
| Plugging in | can stop at one side, keeps blinking, **F** does nothing | stops in the middle, **F** works |
| Steering | 12% dead zone | no dead zone |
| Force feedback | constant force only, weak forces get lost | constant, vibration and spring, friction compensated |
| Proton games that ignore half of every axis | steer to one side only, half gas and brake | fixed by the bridge |
| City Car Driving 1 and 2.0 | no T100 profile | profile included |

<details>
<summary><b>What has been tested</b></summary>

On Arch Linux (kernel 7.3) with Proton 11:

| | Real T100 | Simulated wheel |
|---|---|---|
| Start-up, steering, pedals, buttons | works | works |
| Motor direction and vibration | works | works |
| City Car Driving 1 | works, force feedback not confirmed yet | works, with force feedback |
| City Car Driving 2.0 | not tested yet | works, with force feedback |
| Other games, plain Wine | not tested yet | not tested yet |

Reports are welcome, please add the output of `./bin/t100 doctor`.
</details>

## Tutorial

> **Fasten the wheel to a desk before using force feedback.** The motor is strong enough to throw a loose wheel
> off the table. Keep your fingers out of the spokes.

### 1. Install

You need `git`, Python 3.8 or newer, and for force feedback `dkms` and the headers of your kernel:

| Distribution | Command |
|---|---|
| Arch | `sudo pacman -S --needed git python dkms linux-headers` |
| Debian, Ubuntu | `sudo apt install git python3 dkms linux-headers-generic` |
| Fedora | `sudo dnf install git python3 dkms kernel-devel` |

On Debian the headers are called `linux-headers-amd64`, and a different kernel needs its own headers package.
With Secure Boot you have to enroll the DKMS key. Then:

```bash
git clone https://github.com/Ary-x86/thrustmaster-t100-linux-driver.git
cd thrustmaster-t100-linux-driver
./install.sh --experimental-ffb
```

`./install.sh` without the option keeps the simpler force feedback of your kernel and needs no `dkms`.

### 2. Connect the wheel

![Pedals into the wheel first, then the power cable into the wall socket, USB into the PC last](docs/images/cables.svg)

Use a USB port of the PC itself, not a hub. If the wheel was already connected, unplug USB and plug it in again.

### 3. Check the light

![Solid red is good. Blinking: press F once. Green: press both pedals and F together](docs/images/light.svg)

Blinking means that the wheel pulls itself to the middle. That disturbs the force feedback of your games.

### 4. Test it

Press each pedal once, because until then they count as half pressed.

```bash
./bin/t100 doctor                   # every line should say "ok"
./bin/t100 monitor                  # turn the wheel and press things, the numbers should change
./bin/t100 ffb-test --strength 40   # the wheel moves: first left, then right
```

`doctor` also looks for City Car Driving. Ignore those lines if you do not have it.

### 5. Set up your game

![Steam properties: Controller, Disable Steam Input. General, launch options for the bridge](docs/images/steam.svg)

1. **Steam games:** turn Steam Input off for the game (1 in the picture), so that it sees a wheel and not a gamepad.
2. **Start the game** and open its control settings. Choose the wheel, it is called
   *Thrustmaster F430 Force Feedback* or *T100*. If there is a profile for it, you are done.
3. **No profile?** Assign steering, gas and brake by moving them, then the [buttons](#buttons). If the game asks for
   the steering range, start with 270 degrees.
4. **Switch force feedback on** in the game. If the wheel pulls away from the middle in corners, turn on the
   game's option to invert it.
5. **Only in Proton games: does it steer to one side only, or stop at half gas?** Then the game needs the bridge.
   Enter this under launch options (2 in the picture), with the folder where you put this project:

   ```
   "/path/to/thrustmaster-t100-linux-driver/bin/t100" bridge -- %command%
   ```

   The wheel is now called *Thrustmaster T100 (bridge)* in the game, so select it again. Do not use the bridge for
   games that work without it.

## Example: City Car Driving 1

```bash
./bin/t100 ccd install    # adds the T100 profile to both games
```

Start the game and open **Settings → Controls**.

![Control unit Steering wheel, set of settings Thrustmaster T100, then advanced settings](docs/images/ccd1-controls.jpg)

1. Control unit: **Steering wheel**.
2. Set of settings: **Thrustmaster T100**.
3. Open **advanced settings** to switch on force feedback. It is off by default.

![Group Feedback, tick Switched on, then back and apply](docs/images/ccd1-feedback.jpg)

1. Group of settings: **Feedback**.
2. Tick **Switched on**.
3. Press **back**.
4. Press **apply**.

## Example: City Car Driving 2.0

This game needs the bridge. `./bin/t100 ccd install` adds the profile and prints the complete launch option for you.
Paste it into Steam as in [step 5](#5-set-up-your-game), then start the game and open **Settings**.

![Controls, device Steering wheel, preset Thrustmaster T100, apply](docs/images/ccd2-controls.jpg)

1. Open **Controls**.
2. Device: **Steering wheel**.
3. Preset: **Thrustmaster T100**.
4. Press **Apply**. Force feedback is already on.

To drive off with an automatic: hold the brake, hold **Square** for two seconds until the engine runs, press the
right paddle until the display shows **D1**, release the parking brake with **Cross**.

The game needs a lot of memory: about 8 GB with medium to high graphics settings, about 6.5 GB with the lowest. If it
suddenly disappears while loading, the PC probably ran out of memory. Close other programs first.

## Buttons

Most games show the number of a button. The last column is what the City Car Driving profiles use.

| Wheel | Number | City Car Driving |
|---|---|---|
| Left / right paddle | 1 / 2 | previous / next gear |
| Triangle | 3 | headlights |
| Square | 4 | engine |
| Circle | 5 | seat belt |
| Cross | 6 | parking brake |
| Select / Start | 7 / 8 | back / confirm in the menus of 2.0 |
| R2 / L2 | 9 / 10 | right / left indicator |
| L3 | 11 | clutch, hold it to change gear in a manual car |
| R3 | 12 | high beam (1 only) |
| D-pad | | look around, change camera (1 only) |

Some games start counting at 0. The **F** button never reaches the PC. If your wheel sends other numbers, run
`./bin/t100 capture` and then `./bin/t100 ccd install`.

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
| No force feedback in a game | Switch it on in the game. In City Car Driving 1 it is [off by default](#example-city-car-driving-1) |
| Steers to one side only, or half gas at most | Use the bridge, see [step 5](#5-set-up-your-game) |
| 2.0 has no T100 preset | A game update removed it: `./bin/t100 ccd install` |
| Game picks another controller | Unplug it, or select the T100 in the game |
| Game shows an Xbox controller instead | Steam → game → **Properties → Controller → Disable Steam Input** |
| A game does not see the wheel through the bridge, or `doctor` reports a problem with the bridge | `./install.sh`, then log out and back in |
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
