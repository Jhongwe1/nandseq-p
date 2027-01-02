# A NAND flash that loses its power, inside the FPGA

*Nothing here has run on a board yet. What has to come out is in [answers.txt](answers.txt), and it was there before the first try.*

The chip finds out what a power cut does to a page of a NAND flash. It cuts the power on the clock cycle that it was told, powers up again, reads the page, and counts. In simulation
1,000,000 power cuts took two and a half hours. In an FPGA the same clock cycles take **5 minutes and 15 seconds**.

But the boards that [fpgas.online](https://fpgas.online/) lends to everybody have no socket for a flash. So this folder has one as logic, [nand.v](nand.v), for the same FPGA, and the
letter `N` of [the text port](../text_host.v) connects it to the chip. **It is a model**, made to be the same as the one in C that this project uses in simulation ([cosim/](../../cosim/README.md)).
That every bit of a page has a moment of its own in which it changes is an assumption, not a measurement.

## What the flash does

| | |
|---|---|
| Commands | reset, program a page, read a page, erase a block. R/B#, and the busy times of the model in C |
| Shape | pages of 528 bytes, 32 to a block, 65,536 blocks. It has room for eight blocks at a time, in 73 block RAMs |
| Power | can go on any clock cycle. Each bit that had to change has done so or not, 4,224 in a page and 135,168 in a block |
| What it cannot do | sets `wrong`, which the chip can see on `ui_in[5]`: another command, a mistake on the bus that would change an answer, a block that it has forgotten |
| Size | 6,600 LUTs, 7,500 flip-flops, no multipliers. Together with the chip 19,000 of the 134,600 LUTs of an Artix-7 200T |

**When the power goes, no cell is worked out.** The flash keeps what was written, and how far the program or the erase had come. Only when a byte is read, its eight cells are
asked: is your moment before that? The moment is a hash, two multiplications of 64 bits for each cell. Four cells are done on a clock cycle, and that is faster than
anybody can read.

## Is it the same as the model in C?

| Question | Check |
|---|---|
| Does it give the same answer on every clock cycle? | `make random`: a host that does anything ONFI allows, in any order and with any timing, with power cuts and resets at any moment. 2,000 flashes, 400,853,356 clock cycles, 32,435 power cuts: R/B# and DQ are the same on each cycle, also while the byte on DQ is not ready yet. 6,774 of the cuts are aimed at a clock cycle on which a cell is just at the limit |
| With other numbers, too? | `make random TIMES=other`: other busy times, other cells, room for four blocks. 2,000 flashes, 248,539,041 clock cycles, 29,002 power cuts |
| And what the FPGA gets? | `make netlist`: the same host, and the LUTs, flip-flops and block RAMs that Yosys makes of it |
| Does `wrong` know everything that it cannot do? | 279 things, one at a time, and it says so each time |
| Would a mistake be noticed? | `make mistakes`: 34 planted ones in its logic, for example a cut that comes one clock cycle late, a limit that is too high by one part in 16,777,216, R/B# high too soon, the page before. All are noticed |
| Does an experiment of the chip come out the same? | `make run`: the chip's RTL with this flash, and the one in C on the same pins. All three experiments below, and on each of their clock cycles the two flashes say the same |

## The experiments

[questions.txt](questions.txt) has three. The host writes one of them into the chip's memory, says GO, and comes back at the end.

| | Power cuts | Clock cycles | TRACE at the end |
|---|---|---|---|
| `201-cuts` | on every tenth clock cycle of a page program | 2,282,455 | `218e2ea1` |
| `2000-cuts` | on every clock cycle of a page program | 22,929,196 | `6234c1fa` |
| `million-cuts` | on every clock cycle of a page program, 500 times each. No page is used twice | 11,464,305,638 | `d575cf3c` |

**One number is enough.** TRACE is the chip's signature of all its output pins on all clock cycles ([docs/isa.md](../../docs/isa.md) 14.8). In the last two the chip also puts the number of
wrong bits of every page on DQ, where only TRACE looks at it. So if this number is right, then so was every pin on each of the 11 billion clock cycles, and the count of each of the
million pages. The chance that it is right by luck is one in four billion. The other results, 16 times TRACE on the way and 200 sums of the counts, are there to find the place if it is not.

**Who says what is right?** Two ways that have nothing in common but the rules, and both give [answers.txt](answers.txt), byte for byte:

- **The chip's RTL with this flash**, in simulation, and the model in C on the same pins: `make run NAME=million-cuts`. It has run all 11,464,305,638 clock cycles.
- **Python**, with no RTL, no Verilog and no C: the model of the chip, and the formula for the cells. 55 rounds run on the model, every pin on every clock cycle is foretold and compared, and the
  million is put together from such rounds. It needs newer files of `sw/` than this branch has, so it will be here with the next release.

## What counts on a board

Written before the first board has run it.

- **The bitstream** is one file for all boards: `acorn-nand` in [acorn.sha256](../boards/acorn.sha256). It is the chip of [acorn.md](../acorn.md) with the flash next to it. Its clock is 36.36 MHz and not 40, as with
  the flash the longest path takes 26.0 ns, and 27.4 in `wrong-flash` below. Everything is counted in clock cycles, so no answer depends on that. In simulation its netlist passes the 50 tests of the chip,
  and as a whole board, asked through its serial port, it has given the right answers to zero.py and to `201-cuts`. The file was read back, too.
- **The questions and the answers** are the two files with the SHA-256 `d08576ecb8ca9dddcfb1b084790c48a9308bc42003a788977c48bed77e96f247` and
  `721f152ae70d63d041da72932ccfd2072cc6ed33ad68632f404b5c8f6b776084`. The computer next to the board gets the first one only.
- **No host and no start of the clock can change an answer.** A program in the chip can see the pins of the host and the chip's clock TS, and on a board both are another one each time. So
  [one_answer.py](../test/one_answer.py) `--nand 201-cuts` simulates the chip and this flash with both unknown, and also what an earlier question has left in the memory. At the end each bit of TRACE is
  known all the same, and it is the right one: for `201-cuts` after 2,282,455 clock cycles, for `2000-cuts` after 22,929,196, and for the flash's question zero after 78,457,591. `million-cuts` is too long for
  this. But it is the program of `2000-cuts`, and only six of its words are other ones, 168 to 170, 336, 337 and 339: more rounds, and other pages.
- **Question zero comes first**, as in acorn.md and with the same rule: if it fails, the bitstream is wrong, and nothing else is asked. Here it has two parts. [zero.py](../zero.py) is for the chip. The
  other one is for the flash, [zero.txt](zero.txt): the chip writes eight blocks, all that the flash has room for, and reads them again only then, 32 times with other words, 8,192 pages. After that
  each bit of the 66 block RAMs with the pages has been 0 and 1. The power stays on. No bit may be wrong, and TRACE has to be `36c8a0fb`: [answers-zero.txt](answers-zero.txt), from the chip's RTL in
  simulation with the model in C on the same pins. `make mistakes` shows that one bit that stays 0 is found.
- **A board passes if** TRACE and all results of the three experiments are the ones in answers.txt: [judge.py](judge.py) says so.
- **A wrong flash has to be noticed.** A second bitstream, `wrong-flash`, has the same chip and a flash with one mistake: a moment that is just at the limit counts as before it. That is one of
  16,777,216. Question zero and the two short experiments cannot see it, as among their bits is no such cell, and they have to stay as they are. Among the 4,224,000,000 bits of the million there are
  353. Of these 244 read 0 and not 1: the program had come just as far as their moment. The other 109 read 1 and not 0: the flash also asks whether an erase that was cut has changed a cell
  back. None was cut, so that limit is 0, and so is the moment of these cells. So on a board that has passed, the million has to end with TRACE `b5fc60d5`, and 138 of the 200 sums have to be other
  ones, lower by 135 in all: [answers-wrong-flash.txt](answers-wrong-flash.txt), SHA-256 `a9b1cc7ac32db96bead72672a08bd07714b84544a4dc5ca497248b049bbf7a88`. This file comes from the same two ways as the
  right answers, Python and `make run WRONG_FLASH=1 B=build/wrong NAME=...`, and both have given it before any board.
- **The boards** are those that have passed the questions of acorn.md, and at least three.
- **The first run counts.** If a character gets lost on the wire, [play.py](../play.py) asks the whole question again, and says how often. A wrong answer is never asked again. If somebody else
  uses the board or restarts it in the middle, the run begins again, and this page says so. A board that fails stays on this page.

## What this cannot show

- Anything about a real flash. The cells are a formula. What is real here is the chip's side: that it cuts the power on the cycle that was asked for, a million times in a row, and
  counts right, in hardware.
- A real supply. This one is gone on one clock edge, and a real one falls slowly.

## Run it

```sh
source <oss-cad-suite>/environment      # Yosys and Verilator, the release of 2026-12-10
cd fpga/nand
make random                             # 200 flashes: half a minute with the build
make run NAME=2000-cuts                 # the chip, this flash and the model in C. Ten seconds after the build. NAME=million-cuts: two and a half hours
make mistakes                           # 34 planted ones, and 3 faults in its memory. Three minutes
make board-test                         # a whole board in simulation, asked over its serial port
make -C .. BOARD=acorn NAND=1 BUILD=build/acorn-nand                     # the bitstream, in the container of boards/acorn.mk
python3 ../zero.py --mhz 36.3636                                         # next to the board
python3 ../play.py zero.txt zero-of-the-board.txt --mhz 36.3636
python3 ../play.py questions.txt answers-of-the-board.txt --mhz 36.3636  # about six minutes
python3 judge.py --zero zero-of-the-board.txt && python3 judge.py answers-of-the-board.txt
```
