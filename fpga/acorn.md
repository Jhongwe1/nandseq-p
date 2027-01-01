# The chip on a borrowed FPGA

*Nothing has run on a board yet. "What counts" is written before the first board is touched, and the results will come below it, also the bad ones.*

[fpgas.online](https://fpgas.online/) lends FPGA boards to everybody over the internet. Five of them are SQRL Acorn CLE-215+ cards: a Xilinx
Artix-7 200T on an M.2 card, each in its own Raspberry Pi 5. On them the chip leaves the simulation for the first time.

- **The chip is `src/` of the release [v2.0-rc1](https://github.com/Jhongwe1/nandseq-p/releases/tag/v2.0-rc1), not changed**, with four lanes and 1,024 words, at 40 MHz. The rest of the FPGA is the
  text port and the self test of every other board ([README.md](README.md)).
- **No flash.** The card has no socket, so the chip's pins stay inside the FPGA. What it drives on `uio` comes back to it. TRACE sees all of its output pins on
  every clock cycle ([docs/isa.md](../docs/isa.md) 14.8).
- **Nothing is written to the card's own flash.** The bitstream goes into the FPGA's memory, and at the end the card starts from its flash again.
- The tools are free: Yosys, nextpnr-xilinx and Project X-Ray, in one container ([boards/acorn.mk](boards/acorn.mk)).

## What counts, written before the first board was touched

**The bitstream.** One file for all boards, with the SHA-256 `<<<bitstream>>>`. It needs <<<ns>>> ns of the 25 that a clock cycle has, by the tools' numbers
for the FPGA and [our own look at them](sta.py), which is stricter than nextpnr's report. The same netlist has answered <<<n>>> of the questions below in simulation, all of them right.

**The questions.** [experiments.py](experiments.py) makes them, and everybody gets the same files from it:

| | How many | Clock cycles | Who says what is right | SHA-256 of the questions, and of the right answers |
|---|---|---|---|---|
| Short | 1,000 random experiments | 1,318,191 | the Python model of the chip | `b2ae160837bd7694e8ce15d72af9801b8578a4ab4bf0d685387e68deecbe5b6e`, `4d7387f1dc1a16da0620e9c015ff957c4f66e4bcd8e3d1f65f7a3d47261cde7d` |
| Long | 20, random ones that begin again where they end | 1,674,483,848 | the chip's RTL in simulation | `0b49d5f7e28efc3c229f7482322cacaa1b4a8d62651d4935011ee3d0ea4b051d`, `603e9c6bc483365a0e185f2eeccf0a3c9dab3805e839bdda9ff59579d1ca5292` |

In 20 of the short ones one bit of the image is wrong on purpose. [play.py](play.py), the program next to the board, does not know which, and does not know any right answer.

**A board passes if** the TRACE of 980 short and 20 long experiments is the right one, and that of the 20 spoiled ones is not.

**The wire may fail, and the chip may not.** A character can get lost between the FPGA and the Raspberry Pi. So play.py reads the image back before the script starts,
and reads TRACE two times. If something is missing, it asks the whole question again, at most five times, and the table says how often. A wrong TRACE
is never asked again.

**A wrong chip has to fail.** A second bitstream has one mistake in the chip: the check unit forgets to invert (`INV` in [nandseq_drain.v](../src/nandseq_drain.v), number C1 in
[test/mutation](../test/mutation/run_rtl_mutants.py)). Of the 99 planted mistakes there it is one of those that the questions see least. In simulation it gives another TRACE for
`seed4`, `seed420` and `seed640`, and for nothing else. On a board it has to do just that, with the same wrong answers.

**Boards.** All that are free, and at least three. The first run on each one counts. If somebody else uses it or restarts it in the middle, the run begins again, and this page
says so. A board that fails stays in the table.

**What this cannot show.** An FPGA is not the chip: another technology, and another clock limit. And the chip meets no flash here. It shows that the RTL does in hardware what the
simulation says, on every output pin and every clock cycle.

## Results

None yet.
