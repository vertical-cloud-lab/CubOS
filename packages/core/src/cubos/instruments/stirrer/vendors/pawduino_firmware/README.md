# Stirrer firmware for the PANDA Arduino (`pawduino` vendor)

The `pawduino` stirrer driver, [`../pawduino.py`](../pawduino.py), sends two commands to the
PANDA Arduino: `30` to set the speed and `31` to read it back. The stock PANDA firmware doesn't
have them. This directory adds them.

| file | what it is |
|---|---|
| `include/Stirrer.h`, `src/Stirrer.cpp` | the stirrer: fan PWM, the Hall-sensor speed loop, the kick from rest, stall recovery and timed runs |
| `panda_arduino_228615b.patch` | wires it into [BU-KABlab/PANDA_Arduino](https://github.com/BU-KABlab/PANDA_Arduino) at `228615b`: the two command codes, their cases in `processCommands()`, and `setupStirrer()`/`updateStirrer()` in the sketch. It also carries a one-line build fix for `228615b` (see below) |

## Building the stir module

The hardware is documented in byu-vcl:

- [Build guide](https://github.com/vertical-cloud-lab/byu-vcl/blob/main/hardware/vial-stirrer-cubxl/BUILD.md):
  parts, printing, wiring and the junction board, assembly, flashing, first spins, and adding the
  vial to the deck file.
- [Design notes](https://github.com/vertical-cloud-lab/byu-vcl/blob/main/hardware/vial-stirrer-cubxl/README.md),
  including [the Uno wiring](https://github.com/vertical-cloud-lab/byu-vcl/blob/main/hardware/vial-stirrer-cubxl/README.md#driving-it-from-the-cubxls-arduino-uno).
- [The under-deck version](https://github.com/vertical-cloud-lab/byu-vcl/blob/467ced4/hardware/vial-stirrer-cubxl/under-deck/README.md):
  the drive hangs under the deck, and the 9 mm deck is the spacer between the magnets and the
  vial. It holds speed better than the on-deck module and is the version to build now. It's on
  byu-vcl PR #348 until that merges.

## Wiring

| Uno pin | goes to | for |
|---|---|---|
| D10 (OC1B) | the MOSFET gate, through 100 Ω (10 kΩ gate pull-down on the module) | fan PWM, 200 Hz |
| D2 (INT0) | the US1881 Hall output (10 kΩ pull-up to 5 V on the module) | one pulse per turn |
| 5 V, GND | the module | power |

The PWM uses Timer1. The stock firmware touches Timer1 only when `EMAG` is pin 9 or 10, and it
is 11.

## Build and flash

```bash
git clone https://github.com/BU-KABlab/PANDA_Arduino.git && cd PANDA_Arduino
git checkout 228615b
cp -r <this directory>/include <this directory>/src .
git apply <this directory>/panda_arduino_228615b.patch
pio run -e uno                                   # build
pio run -e uno -t upload --upload-port <port>    # flash
```

This replaces the board's whole firmware, so the capper, lights and pipette run on the new image
too. Back up the old flash first (`avrdude -p atmega328p -c arduino -P <port> -b 115200 -U
flash:r:backup.hex:i`), and check them again afterwards.

Built with PlatformIO for the Uno on 2026-12-05: flash 16,308 → 19,210 bytes of 32,256, RAM
1,415 → 1,496 of 2,048.

`228615b` doesn't compile as it is: `mixInPlace()` gives `dwell_ms` a default in both
`Pipette.h` and `Pipette.cpp`. The patch removes the one in `Pipette.cpp`.

If the board already runs a modified PANDA firmware, apply the same changes to that tree.
Command 29 is left free because the CubXL's build uses it for a pipette-driver status command.
The CubXL's own version is byu-vcl's
[`cubos/firmware/panda-arduino-stirrer.patch`](https://github.com/vertical-cloud-lab/byu-vcl/blob/main/cubos/firmware/panda-arduino-stirrer.patch).

## Commands

| send | does | replies |
|---|---|---|
| `30,<rpm>` | stirs at `rpm` (clamped to 100–2000) until told to stop | `OK:{"msg":"Stirring","v":[600.00]}` |
| `30,<rpm>,<seconds>` | the same, and stops itself after `seconds` | `OK:{"msg":"Stirring","v":[600.00,20.00]}` |
| `30,0` | stops | `OK:{"msg":"Stirrer off"}` |
| `31` | reads the state | `OK:{"target":600,"setpoint":400,"rpm":387.0,"duty":0.312,"stalled":0,"left_s":120}`; `left_s` is -1 when the stir is untimed |

The firmware never prints unprompted, so `PawduinoLink`'s one reply per command still holds. If
no Hall pulse arrives for six control updates in a row, kicking the fan between them, it stops
the fan and sets `stalled`. That takes about 12 s. Opening the serial port resets the board,
which also stops the stirrer.

## Checking it

With the module plugged in, `31` should reply `"target":0`. `30,600,20` should bring `rpm` near
600 within a few seconds (it updates every 2 s) and stop by itself at 20 s.

In CubOS, the gantry YAML entry is

```yaml
  stirrer_1:
    type: stirrer
    vendor: pawduino
    port: /dev/ttyACM0   # exactly the same string as every other pawduino instrument's
```

and `connect()` refuses a board whose firmware doesn't answer `30` and `31`.

## Tuning

The gain, the ramp, the kick length, the start duty and the number of stall retries are at the
top of `Stirrer.h`. On the under-deck module, starts from rest were unreliable at
`STIR_DC_START` 0.30, and byu-vcl's test record suggests about 0.45 or a 1 s kick. That change
hasn't been tested, so it isn't made here.

The firmware drives one stirrer per board.
