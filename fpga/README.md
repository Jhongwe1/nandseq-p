# The chip on an FPGA board

The same RTL as in `src/`, on a board that anybody can buy, next to a real flash: so that the first power cut of a real part does
not have to wait for silicon. Everything is built with open-source tools. **Nothing here has run on a board yet.** What is below
comes from the tools and from simulation.

```sh
source <oss-cad-suite>/environment      # Yosys, nextpnr, Apicula, openFPGALoader: the release of 2026-12-10
make -C fpga                            # the bitstream for a Sipeed Tang Nano 20K; about ten minutes
make -C fpga load                       # into the FPGA. An LED says that the chip works: nothing has to be connected
python3 fpga/board.py random            # 1,000 random experiments, on the board and on the Python model: every pin on every clock cycle
make -C fpga board-test                 # the whole board in simulation; half a minute
make -C fpga -j4 netlist-test           # the chip's own tests, on the netlist that is in the bitstream
```

## What is on the FPGA

```
USB cable ─► text_host.v ─► SPI port ┐
                 ▲                   src/project.v ─► port ─┬─► socket for a NAND       + its power switch
             self_test.v             (not changed)          └─► socket with eight pins  + its power switch
                                                                (SPI flash or I2C EEPROM) ◄─ a buffer ◄─ another controller
```

- **The host is a text port.** The frames of [docs/info.md](../docs/info.md) go in as hex digits, a line for each, and what MISO
  said comes back the same way. `07 b0 00 00 00 00` asks how many words BUF has; the answer is `000000000400`. So a terminal is
  enough to talk to the chip, and a file of frames is an experiment. [text_host.v](text_host.v) has the rest: comments, a reset,
  who gets the pins, a faster rate.
- **The board tests the chip by itself.** After a reset [self_test.v](self_test.v) types "An image" of docs/info.md into that port,
  looks at the two answers, and lights LED 0.
- **[board.py](board.py) is the other end of the cable**, in plain Python. `random` takes the images of the chip's lockstep test, runs each one on the
  board and on the model, and compares TRACE. Images whose result depends on the PC are left out: a lane can read the clock and the pins of the host.
- **At most one socket is connected.** The other one has no supply, and none of its pins is high. After a reset that is true for
  both.
- **The flash may have another controller**, a computer with Linux for example. After `L` the computer has the bus, and the chip
  has inputs only and the power switch: see below.
- **BUF is block RAM** behind the names of the two IHP macros ([sram.v](sram.v)).

Between the chip and the pins there is no flip-flop, and the clock is 40 MHz. So a clock cycle here is a clock cycle of the chip:
the power-cut experiment of [docs/experiment.md](../docs/experiment.md), sent through the USB port of the simulated board, ends
with the same TRACE as on the Python model, on the RTL and on the netlist of the ASIC.

## Size and speed

Four lanes and 1,024 words, the shape of the chip. nextpnr's own report is slower than this, as it follows paths through the
asynchronous resets of the flip-flops, which take nothing in while the reset is on. [sta.py](sta.py) leaves those out; with them
it gives nextpnr's number to the picosecond.

| FPGA | on this board | lanes | LUTs | flip-flops | fastest clock |
|---|---|---|---|---|---|
| Gowin GW2AR-18 C8/I7 | Sipeed Tang Nano 20K | 4 | 17,123 of 20,736 | 4,094 of 15,552 | **40.0 to 41.7 MHz** with ten runs on two computers; the seed in tangnano20k.mk has 41.2 on a Mac |
| | | 3 | 13,718 | 3,508 | 41.8 to 43.6 MHz with three seeds |
| | | 2 | 10,189 | 2,922 | 41.8 to 43.1 MHz with three seeds |
| Gowin GW5A-25 C1/I0 | Sipeed Tang Primer 25K | 4 | 19,583 of 23,040 | 4,088 | 39.1 to 40.7 MHz with three seeds, on a trial that takes its clock straight from a pin |
| Lattice ECP5, speed 8 | OrangeCrab 25F; ECP5-5G evaluation board | 4 | 19,275 of 24,288 | 3,878 | 41.8 to 46.5 MHz |
| | | 2 | 11,053 | 2,706 | 46.0 MHz |
| Lattice ECP5, speed 6 | ULX3S, iCESugar-Pro, Colorlight i5 and i9 | 4 | 19,275 to 23,857 | 4,089 | 30 to 35 MHz, whatever the size of the FPGA: **too slow** |
| | | 2 | 13,415 | 2,917 | 38.0 to 39.2 MHz: too slow, just |

The first three lines are the whole board, as `make` builds it. The others are trials of the chip without a text port and a self test. The same seed gives
another result on another computer: 40.9 MHz on one with an x86 processor and 40.0 on a Mac. `make` says so when it is too slow, and then
another SEED helps.

An iCE40 (7,680 LUTs at most) and the Tang Nano 9K (8,640) are too small even for two lanes. On the Gowin parts BUF takes two of
46 block RAMs, and the text port one.

## The pins of the Tang Nano 20K

These are pins of the FPGA. On the board, count from the end with the USB connector, which is up here: all versions of
the schematic have this order, but on an early board (v3920) some of the printed numbers are wrong. All of them are at 3.3 V.
[boards/tangnano20k.cst](boards/tangnano20k.cst) says why these and not others.

```
left    73  74  75  85  77  15  16  27  28  25  26  29  30  31  17  20  19  18  3V3 GND
right   5V  GND 76  80  42  41  56  54  51  48  55  49  86  79  GND 3V3 72  71  53  52
```

| NAND, TSOP-48 | | board | | eight pins | SPI flash | I2C EEPROM | board |
|---|---|---|---|---|---|---|---|
| 29-32 | I/O0-I/O3 | 27, 28, 29, 30 | | 1 | CS# | A0, to ground | 71 |
| 41-44 | I/O4-I/O7 | 31, 42, 41, 48 | | 2 | DO | A1, to ground | 55 |
| 16, 17 | CLE, ALE | 73, 25 | | 5 | DI | SDA | 54 |
| 18, 8 | WE#, RE# | 77, 74 | | 6 | CLK | SCL | 56 |
| 9, 19 | CE#, WP# | 26, 51 | | | power switch | power switch | 49 |
| 7 | R/B# | 72 | | 8 | VCC | VCC | 85 (listens) |
| | power switch | 79 | | | | | |
| 12, 37 | VCC | 80 (listens) | | | | | |

A power switch is on while its pin is high, so the host's `N`, `S`, `I` or `L` turns it on, and the chip's trigger turns it off. Each of the
two needs a resistor to ground, so that it is off before the FPGA has its bitstream. The pull-ups of R/B#, CS#, SDA and SCL
hang on the supply behind the switch.

### When a computer is the controller

```
the computer's CS#, CLK, DI ──► 74LVC245 ──► the flash's CS#, CLK, DI ──► the chip listens (71, 56, 54)
                                supply: the flash's, behind the switch
                                OE#:    53, low after L
the flash's DO ──► 1 kohm ──► the computer
```

The buffer is there for the moment of the cut. The computer does not know that the flash has lost its supply, and holds CS# high.
Without the buffer the flash would live on from that pin. The buffer goes off on the same clock edge as the power switch, and an LVC part
lets no current through its pins without a supply (I<sub>off</sub>, 10 µA at most); a 74HC245 does. While the chip has the bus itself, after `S`, the buffer is
off, so nothing has to be unplugged. The computer needs no program of ours.

The match unit sees CS# go high, and the power goes DELAY + 4 to DELAY + 5 clock cycles later, as the computer's clock is not ours. The chip has CS#
on two of its pins, `uio[0]` for programs/nor.pio and `uio[4]` for Raspberry Pi's spi_cpha0_cs, which wants it next to CLK.

## How it is checked

| Question | Check |
|---|---|
| Is block RAM the same as the SRAM macro? | proven for every sequence of inputs that the chip can give it (`test/sram_equal.sby`); three planted mistakes are found. All tests in `test/` pass with it |
| Is the netlist still the chip? | `make netlist-test`: all whole-chip tests of `test/` on Yosys' models of the FPGA's cells |
| Does the board pass everything on? | `make board-test`: self test, text port, and the power-cut experiment from the USB port to the pins of a NAND model that checks every timing |
| Does the chip only listen? | the same: whatever its program drives, another controller's signals stay as they are. When the power goes they are gone on the same clock edge. Five planted mistakes are found |
| Does an SPI NAND flash get what it needs? | `make board-test` as well, with the model of a W25N01GV: the chip finds the first bit that an erase takes, with the same TRACE as in Python. And while Linux erases and writes, it cuts the power in the erase that was asked for |
| Does board.py say when a chip is wrong? | `make board-test` runs it against the simulated board: 17 random experiments have the TRACE of the model, and one with a wrong TRACE is found |
| Is it fast enough? | `make` fails when it is not. It also prints how long the end of a reset takes to reach the last flip-flop: 5.8 ns of 25 |

**What this does not show.** The delays are the tools' own numbers for the FPGA, not measured ones. The routing is not simulated.
A real board has wires, and nobody has looked at these pins with a logic analyzer yet.
