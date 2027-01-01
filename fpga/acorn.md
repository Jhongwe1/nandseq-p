# The chip on a borrowed FPGA

*Nothing has run on a board yet. "What counts" is written before the first board is touched. The results will come below it, also the bad ones.*

[fpgas.online](https://fpgas.online/) lends FPGA boards to everybody over the internet. Five of them are SQRL Acorn CLE-215+ cards: a Xilinx
Artix-7 200T on an M.2 card, each in its own Raspberry Pi 5. On them the chip leaves the simulation for the first time.

- **The chip is `src/` of the release [v2.0-rc1](https://github.com/Jhongwe1/nandseq-p/releases/tag/v2.0-rc1), not changed**: four lanes, 1,024 words, 40 MHz. Around it is a
  [text port](text_host.v): a line of hex digits goes to the chip's SPI port as a frame, and the answer comes back as text.
- **No flash in the socket, as there is none.** The chip's pins stay inside the FPGA. For the experiments on this page nobody is at the other end, and what the chip drives on `uio` comes back to
  it. For those of [nand/](nand/README.md) a NAND flash that loses its power is in the same FPGA, as logic. That page has its own rules.
- **TRACE is the answer.** This register of the chip is a signature of all its output pins on every clock cycle of an experiment ([docs/isa.md](../docs/isa.md) 14.8).
- **The card's own flash is not written.** The bitstream goes into the FPGA's memory, and at the end the card starts from its flash again.
- The tools are free: Yosys, nextpnr-xilinx and Project X-Ray, in one container. [boards/acorn.mk](boards/acorn.mk) has the command.

## What counts, written before the first board was touched

### The bitstream

One file for all boards: `acorn-4` in [boards/acorn.sha256](boards/acorn.sha256). Whoever runs the command gets the same file.

- The longest path takes 23.6 ns of the 25 that a clock cycle has. These are not Xilinx' numbers: they come from Project X-Ray and nextpnr-xilinx, for a part of any speed grade.
  nextpnr's own report is faster, but it leaves out every path from and to a block RAM, and some others. [sta.py](sta.py) puts them in.
  So they are only a hint. Whether it is fast enough, the questions on the board say.
- In simulation the netlist of this bitstream passes the 50 tests of the chip in [test/](../test/). As a whole board, asked through its serial port, it has given the right answer to question zero and
  to the first 7 questions below.
- Simulation does not see what the tools write into the file. So it was read back ([test/read_back.py](test/read_back.py), which also has to find nine planted mistakes). All 724,700 bits that the
  routed design asks for are in it, and the only others are 48 for the voltage of the clock's pins. The PLL, the clock's pins and the serial pins are set as in a
  [bitstream of Vivado for the same card](https://github.com/fpgas-online/fpgas.online-test-designs/releases/tag/vivado-bitstreams-v0.0-496-gf162f60). The pins of the card's own flash are not used.

### Question zero: is the bitstream what it should be?

To read the file back shows what is in it, and not what the FPGA makes of it. So three things come before all other questions, on each board and with each bitstream ([zero.py](zero.py)):

| | What has to come out |
|---|---|
| Who are you? | The ID of the chip, `4e530200`, and 1,024 words of memory |
| All 1,024 words are written and read back: `55555555`, then `AAAAAAAA`, then random ones | The same words. So each bit of the chip's block RAMs has been 0 and 1, and no word is another one's place |
| The smallest script: the one command END | It runs for four clock cycles and no pin moves, so TRACE is the fourth number of xorshift32 after 1. One can work that out by hand: 42021, 4080601, 9dcca8c5, `1255994f` |

**If question zero fails, the bitstream is wrong, or the tools that made it, and it says nothing about the chip.** Then no other question is asked, and this is no result of the board, neither a good one nor a bad
one. This page says what was wrong. The bitstream is made again, its new SHA-256 is published here before any board gets it, and the board begins again with question zero. The questions, the answers
and all other rules stay as they are. If the same file passes question zero on another board, then it is this board, and the table says so.

`test/mistakes.py zero` puts faults into the memory in simulation, one bit that stays 0 for example, and question zero finds each of them, with the word and the bit.

### The questions

[experiments.py](experiments.py) makes them. Whoever runs it on this branch, `fpga-boards`, gets the same files. A newer `sw/` makes other random experiments.

| | How many | Clock cycles | Who says what is right | SHA-256 of the questions, and of the right answers |
|---|---|---|---|---|
| Short | 1,000 random experiments | 1,150,819 | the Python model of the chip | `fe344318d52b347aadd660bcb84cdf63948eb5760025601f04626ebe769fd413` `065990b732e63fc5ec1ef15cc1e0bff9c14575fe35c3f27b6f90d7d36facd6b1` |
| Long | 17 of the first 200, each for 30 to 160 million clock cycles | 1,647,620,676 | the chip's RTL in simulation | `d29f510fde919f88f486131a7aef853d9a866947ef128dd0bb75f8487036d898` `17a2cedaade7287aed68e8679a55c424b6d8da8855e069d0b0f778d77011a98e` |

The long ones are random experiments that begin again where they end, for about 100 million clock cycles. This was tried with the first 200: 28 write over their own last word, 143 stop before
30 million clock cycles, and 12 go on for more than 160 million. The other 17 are the questions.

In 20 of the short ones one bit of the image is wrong on purpose. [play.py](play.py), the program next to the board, does not know which ones, and does not know any right answer.
It only writes down what the chip says, and the verdict is made somewhere else.

**A board passes if** question zero is right, TRACE is the right one in 980 short and 17 long experiments, and another one in the 20 spoiled ones.

**The wire may fail, and the chip may not.** A character can get lost between the FPGA and the Raspberry Pi. So play.py reads each image back before it starts the script, and reads
TRACE two times. If something is missing, it asks the whole question again, at most 20 times, and the table below says how often. A wrong TRACE is never asked again. If a board loses too much
at 1,000,000 baud, its run is done at 115,200, and the table says that, too.

**A wrong chip has to fail.** A second bitstream, `wrong-28`, has one mistake in the chip: bit 3 of the register NSCTRL stays 0, so lane 3 never gives up a WAIT. It is number 28 of the
82 planted mistakes of [test/mutation](../test/mutation/run_rtl_mutants.py). The choice had a rule, written down before it was known which one it would be: of those that at least five of the questions see
in simulation, the one that the fewest see. Here these are `seed53`, `seed457`, `seed487`, `seed521` and `seed884`. On a board they have to give another TRACE, with the same wrong numbers as in
simulation, and the 975 others the right one. All 1,000 answers of this chip are `expected.txt` with the SHA-256 `798d6ddabe011906e3839193016860bbd871d4bf525f46185744b1b6c3680655`.

**The boards.** All that are free, and at least three. The first run on each one counts. If somebody else uses it or restarts it in the middle, the run begins again, and this
page says so. A board that fails stays in the table.

**How much margin is there?** The same bits, but for the number by which the PLL divides, make a clock of 50, 57, 67 or 80 MHz. On one of the boards that have passed, the short questions are asked
again at each speed. Nothing has to come out of that: the table says at which clock the first answer is wrong.

### What this cannot show

- An FPGA is not the chip. The technology is another one, and so is what limits the clock. The memory of the chip is a block RAM here.
- Random experiments look everywhere a little. What they do not look at, they do not find. Of the 82 planted mistakes the compiler refuses 4, these questions see 36, and they do not see 42. Most of
  those are in what the host reads, and TRACE has only the pins.

## Results

None yet.

## Run it yourself

```sh
source <oss-cad-suite>/environment                  # Verilator, Icarus Verilog and cocotb, the release of 2026-12-10
cd fpga
python3 experiments.py make build/final             # questions.txt and expected.txt, about a minute
make BOARD=acorn build/acorn-4/ask/ask              # the chip's RTL alone. It answers the questions, too
build/acorn-4/ask/ask build/final/questions.txt > build/final/rtl.txt
python3 experiments.py judge build/final build/final/rtl.txt      # 980 right, and 20 of 20 planted mistakes found
python3 test/mistakes.py ask build/final 28         # the chip with mistake 28: build/final/wrong-28/expected.txt
python3 test/mistakes.py zero                       # a whole board in simulation: does question zero find a fault in the memory?
make board-test                                     # the text port and the chip in simulation
```

The long ones take half an hour: `experiments.py long build/final --rtl build/acorn-4/ask/ask`. The bitstreams need the container: [boards/acorn.mk](boards/acorn.mk), and
[acorn.sha256](boards/acorn.sha256) has the command for each one. With a board: [how to load a file](https://docs.fpgas.online/en/latest/user/boards/acorn/load.html), then
`zero.py` and `play.py questions.txt answers.txt` there (they need only Python and [port.py](port.py)), and `experiments.py judge build/final answers.txt` at home.
