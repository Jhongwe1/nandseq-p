# The chip on a borrowed FPGA

*Nothing has run on a board yet. "What counts" is written before the first board is touched. The results will come below it, also the bad ones.*

[fpgas.online](https://fpgas.online/) lends FPGA boards to everybody over the internet. Five of them are SQRL Acorn CLE-215+ cards: a Xilinx
Artix-7 200T on an M.2 card, each in its own Raspberry Pi 5. On them the chip leaves the simulation for the first time.

- **The chip is `src/` of the release [v2.0-rc1](https://github.com/Jhongwe1/nandseq-p/releases/tag/v2.0-rc1), not changed**: four lanes, 1,024 words, 40 MHz. Around it is a
  [text port](text_host.v): a line of hex digits goes to the chip's SPI port as a frame, and the answer comes back as text.
- **No flash.** The card has no socket for one, so the chip's pins stay inside the FPGA. What it drives on `uio` comes back to it. Its register TRACE is a signature of
  all its output pins on every clock cycle of an experiment ([docs/isa.md](../docs/isa.md) 14.8).
- **The card's own flash is not written.** The bitstream goes into the FPGA's memory, and at the end the card starts from its flash again.
- The tools are free: Yosys, nextpnr-xilinx and Project X-Ray, in one container. [boards/acorn.mk](boards/acorn.mk) has the command.

## What counts, written before the first board was touched

### The bitstream

One file for all boards. Its SHA-256 is `<<<bitstream>>>`.

- The longest path takes <<<ns>>> ns of the 25 that a clock cycle has. These are not Xilinx' numbers: they come from Project X-Ray and nextpnr-xilinx, for a part of any speed grade.
  nextpnr's own report is faster, but it leaves out every path from and to a block RAM, and some others. [sta.py](sta.py) puts them in.
- In simulation the netlist of this bitstream has answered <<<n>>> of the questions below through the serial port, all of them right. And it passes the chip's own tests in [test/](../test/).
- So the numbers of the tools are only a hint. Whether it is fast enough, the questions on the board say.

### The questions

[experiments.py](experiments.py) makes them. Whoever runs it gets the same files.

| | How many | Clock cycles | Who says what is right | SHA-256 of the questions, and of the right answers |
|---|---|---|---|---|
| Short | 1,000 random experiments | 1,150,819 | the Python model of the chip | `fe344318d52b347aadd660bcb84cdf63948eb5760025601f04626ebe769fd413` `065990b732e63fc5ec1ef15cc1e0bff9c14575fe35c3f27b6f90d7d36facd6b1` |
| Long | 20 random ones that begin again where they end | <<<cycles>>> | the chip's RTL in simulation | `<<<long>>>` `<<<long-expected>>>` |

In 20 of the short ones one bit of the image is wrong on purpose. [play.py](play.py), the program next to the board, does not know which ones, and does not know any right answer.
It only writes down what the chip says, and the verdict is made somewhere else.

**A board passes if** TRACE is the right one in 980 short and 20 long experiments, and another one in the 20 spoiled ones.

**The wire may fail, and the chip may not.** A character can get lost between the FPGA and the Raspberry Pi. So play.py reads each image back before it starts the script, and reads
TRACE two times. If something is missing, it asks the whole question again, at most five times, and the table below says how often. A wrong TRACE is never asked again.

**A wrong chip has to fail.** A second bitstream has one mistake in the chip: <<<which one, and where>>>, one of the 82 planted mistakes of
[test/mutation](../test/mutation/run_rtl_mutants.py). The choice has a rule: of those that at least five of the questions see in simulation, it is the one that the fewest see. They are
<<<the questions>>>. On a board they have to give another TRACE, and no other question, with the same wrong answers as in simulation (SHA-256 `<<<wrong-expected>>>`).

**The boards.** All that are free, and at least three. The first run on each one counts. If somebody else uses it or restarts it in the middle, the run begins again, and this
page says so. A board that fails stays in the table.

**How much margin is there?** The same bits, but for the number by which the PLL divides, make a clock of 50, 57, 67 or 80 MHz. On one of the boards that have passed, the short questions are asked
again at each speed. Nothing has to come out of that: the table says at which clock the first answer is wrong.

### What this cannot show

- An FPGA is not the chip. The technology is another one, and so is what limits the clock. The memory of the chip is a block RAM here.
- The chip meets no flash here, and no power is cut. An experiment with power cuts needs a NAND, and it will have rules of its own on this page before it runs.
- Random experiments look everywhere a little. What they do not look at, they do not find: of the 82 planted mistakes, <<<n>>> change no TRACE in these questions.

## Results

None yet.

## Run it yourself

```sh
python3 fpga/experiments.py make final                      # final/questions.txt and expected.txt, about a minute
make -C fpga build/acorn-4/ask/ask                          # the chip's RTL alone (Verilator). It answers the questions, too
fpga/build/acorn-4/ask/ask final/questions.txt > rtl.txt
python3 fpga/experiments.py judge final rtl.txt             # 980 right, and 20 of 20 planted mistakes found
make -C fpga board-test                                     # the text port and the chip in simulation (Icarus Verilog, cocotb)
```

The bitstream needs the container. With a board: [how to load a file](https://docs.fpgas.online/en/latest/user/boards/acorn/load.html), then `play.py questions.txt answers.txt` there
(it needs only Python and [port.py](port.py)), and `experiments.py judge final answers.txt` at home.
