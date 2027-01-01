# USB protocol of the Thrustmaster T100

USB ID `044f:b65a`, low speed, product name `F430 Force Feedback`. It needs no mode switch. The only
extra endpoint is interrupt IN, so everything sent to the wheel uses the control request SET_REPORT.
The full report descriptor is in `tests/data/t100-report-descriptor.bin`.

## Input, report 1

Bit positions are counted after the report ID.

| Bits | Content |
|---|---|
| 0 to 16 | 17 buttons, 12 of them are used |
| 18 to 21 | D-pad, 0 to 7 clockwise from up |
| 22 to 31 | steering, signed, -512 (left) to 511 |
| 32 to 39 | brake (Linux `ABS_Y`), 255 released, 0 pressed |
| 40 to 47 | gas (Linux `ABS_RZ`), 255 released, 0 pressed |

Buttons 1 to 12: left paddle, right paddle, triangle, square, circle, cross, select, start, R2, L2, L3, R3.

- The F button is handled inside the wheel and is never sent to the PC.
- After connecting, the pedals report 128 until they are pressed once.
- **The wheel waits for the PC to read.** After connecting it turns left and right to find its end stops. If nothing
  reads the input reports, it stops there, usually at the right, keeps blinking and ignores F. It continues as
  soon as a program opens it. Windows always reads, Linux only while a device is open, so
  `systemd/thrustmaster-t100@.service` keeps it open.
- The first reports after that can contain nonsense: steering at -512 and buttons that do not exist.
- With combined pedals (green light) both pedals share one axis.

## Direct force, output report 0x40

`40 XX 80 00 00`: `XX` is the force, `80` is none. The stock kernel driver uses this report too.
Values above `80` turn the wheel left. The second axis byte does nothing.

Measured on one wheel: it starts to move at 24 to 36 of 127, about 19 to 28%.
The force stays until the next message, so always send `80` at the end.

## Stored effects

The descriptor also lists part of the USB PID (physical interface device) protocol. Values are signed or
unsigned bytes.

| Report | Direction | Content |
|---|---|---|
| `85 TT` | feature, set | create an effect: 1 constant, 2 spring |
| `86` | feature, get | `86 BB SS`: block number, status 1 = success |
| `41 BB DD` | output | duration in steps of 64 ms, at most 127 (about 8 s) |
| `43 BB CC RR LL RS LS DB` | output | spring: center, coefficients, saturations, dead band |
| `45 BB MM` | output | constant force: magnitude |
| `4a BB OO` | output | 1 start, 3 stop |

A spring that has to stay on must be started again before its 8 seconds are over.

## What the driver does

- Mixes constant and periodic effects every 8 ms and sends them as one direct force.
- Runs springs inside the wheel.
- Raises weak forces above the friction of the gears.
- Slows vibrations down that are too fast to follow. City Car Driving 1 asks for periods of 0 and 10 ms.

## What the games ask for

| Game | Effects |
|---|---|
| City Car Driving 1 | constant, periodic |
| City Car Driving 2.0 | constant, periodic, spring |

In normal corners both ask for a constant force of about a third of the maximum, positive when steering right.
Crashes reach the maximum for a moment.
