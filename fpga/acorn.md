# The chip on a borrowed FPGA

*The first board has run, on 2027-01-01. "What counts" was written before, and [the results](#results) are below it, also the bad ones. The first board has found a mistake
in the answers, and what has changed since then has a (1).*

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
| Short | 1,000 random experiments | 1,151,324 (1) | the Python model of the chip | `fe344318d52b347aadd660bcb84cdf63948eb5760025601f04626ebe769fd413` `b01971b39aca3f30e4ca94059228d66c739a326b0e0399749e24e7220093f800` (1) |
| Long | 17 of the first 200, each for 30 to 160 million clock cycles | 1.65 billion | the chip's RTL in simulation | `d29f510fde919f88f486131a7aef853d9a866947ef128dd0bb75f8487036d898` `17a2cedaade7287aed68e8679a55c424b6d8da8855e069d0b0f778d77011a98e` |

**(1) Changed after the first board, and before the second one.** One of the 1,000 answers was wrong, and one of those of `wrong-28`, and three questions have more than one right answer, so
they do not count any more. And play.py notices more of what a wire can do wrong. [Below](#what-the-first-board-has-found) is how that came out. Before, the SHA-256 of the answers was `065990b732e63fc5ec1ef15cc1e0bff9c14575fe35c3f27b6f90d7d36facd6b1`, and they
were for 1,150,819 clock cycles.

The long ones are random experiments that begin again where they end, for about 100 million clock cycles. This was tried with the first 200: 28 write over their own last word, 143 stop before
30 million clock cycles, and 12 go on for more than 160 million. The other 17 are the questions.

In 20 of the short ones one bit of the image is wrong on purpose. [play.py](play.py), the program next to the board, does not know which ones, and does not know any right answer.
It only writes down what the chip says, and the verdict is made somewhere else.

**A board passes if** question zero is right, TRACE is the right one in 977 (1) short and 17 long experiments, and another one in the 20 spoiled ones.

**The wire may fail, and the chip may not.** A character can get lost between the FPGA and the Raspberry Pi. So play.py reads each image back before it starts the script, and reads
TRACE two times. If something is missing, it asks the whole question again, at most 20 times, and the table below says how often. A wrong TRACE is never asked again. If a board loses too much
at 1,000,000 baud, its run is done at 115,200, and the table says that, too.

(1) Nobody reads back the 17 characters that reset the chip and start the script. So play.py now looks for other signs that they have got there: the chip's clock is near 0 after the reset,
and a script has run at all. And from the reset to GO it may not take more than 0.26 seconds. If it is not so, the question is asked again, too. What TRACE a script gives plays no part in it.
[test/wire.py](test/wire.py) gets each bit of these characters wrong once, and loses each of them once, on a whole board in simulation. Of these 153 ways 95 are noticed, 48 do nothing, and
10 give another TRACE, as the script starts at a wrong place. The play.py of before did not notice 33 of them. If a wire is as good as that of the first board, this happens to one board in 400 at most. Such a board has failed all the
same. But these ten can be tried in simulation, and if one of them gives the same TRACE, this page says so.

**A wrong chip has to fail.** A second bitstream, `wrong-28`, has one mistake in the chip: bit 3 of the register NSCTRL stays 0, so lane 3 never gives up a WAIT. It is number 28 of the
82 planted mistakes of [test/mutation](../test/mutation/run_rtl_mutants.py). The choice had a rule, written down before it was known which one it would be: of those that at least five of the questions see
in simulation, the one that the fewest see. Here these are `seed53`, `seed457`, `seed487`, `seed521`, `seed876` (1) and `seed884`. On a board they have to give another TRACE, with the same wrong
numbers as in simulation, and the others the right one. All 1,000 answers of this chip are [in results/](results/expected-wrong-28/expected.txt), with the SHA-256
`ad3817f8598d8b571eda604801342238350d604ed0528b5ad24ed4b5098ae2c0` (1). Before, it was `798d6ddabe011906e3839193016860bbd871d4bf525f46185744b1b6c3680655`. New are the same four lines, and `seed876`.

**The boards.** All that are free, and at least three. The first run on each one counts. If somebody else uses it or restarts it in the middle, the run begins again, and this
page says so. A board that fails stays in the table.

**How much margin is there?** The same bits, but for the number by which the PLL divides, make a clock of 50, 57, 67 or 80 MHz. On one of the boards that have passed, the short questions are asked
again at each speed. Nothing has to come out of that: the table says at which clock the first answer is wrong.

### What this cannot show

- An FPGA is not the chip. The technology is another one, and so is what limits the clock. The memory of the chip is a block RAM here.
- Random experiments look everywhere a little. What they do not look at, they do not find. Of the 82 planted mistakes the compiler refuses 4, these questions see 36, and they do not see 42. Most of
  those are in what the host reads, and TRACE has only the pins.

## Results

What each board has said is in [results/](results/), as it came. Anybody can judge it: `python3 experiments.py judge results/expected results/2027-01-01-acorn-holly/*.txt`

| Date, UTC | Board | Question zero | Short | Spoiled | Long | Asked again | |
|---|---|---|---|---|---|---|---|
| 2027-01-01 20:02 | acorn-holly | right | 979 of 980 | 20 of 20 | 17 of 17 | 15 times | **Failed**, by the rules and the answers of that day. With the corrected answers it is 977 of 977 |

### What the first board has found

- **2027-01-01, 19:56 UTC.** The rules, the questions, and the SHA-256 of the answers are public: commit `f571e26`.
- **20:02.** The first board. To the question `seed151` it says `2241ed59`, and the answers have `c0f64672`. So it has failed, and it is not asked again.
- **The simulation of the whole board says `2241ed59`, too.** All that it is made of is in `f571e26`. Asked all 1,000 questions through its serial port, by the play.py of that
  commit as the board was, it gives the same answers, and to the 20 spoiled ones the same wrong numbers. Only three can be another one each time. They are below.
- **So the answer was wrong, and not the chip.** The program of this question looks at the pins of the host's SPI port, about 270 clock cycles after its start. A script starts with the
  last bit of GO. On a board CS# goes high only when the end of the line is there, one character later, and that is 338 clock cycles after GO. The model and ask_the_rtl.cpp took it high
  at once, so this was the answer for another host. The chip's own page says it ([docs/isa.md](../docs/isa.md) 14): nothing that the host sends moves an experiment by a cycle, on one
  condition, that its programs do not read these pins. Random programs do.
- **What has changed.** The answers are now made with the pins as [text_host.v](text_host.v) moves them. One of the 1,000 is another one, `seed151`. The questions are the same, byte for
  byte.
- **Another one like it, before any board.** For the chip with the planted mistake, `wrong-28`, the answer to `seed876` was wrong in the same way. ask_the_rtl.cpp looked whether the script has ended
  as soon as CS# was high. A computer needs about 0.1 ms until then. So not five of the questions see this mistake, but six. Mistake 79 is also seen by six now. The choice stays as it was.

**Are there more like this one?** Two things are never the same on a board: where the chip's clock TS stands when a script starts, and when play.py looks whether it has ended. A program
can see both. So [test/one_answer.py](test/one_answer.py) simulates the chip with these values unknown. What depends on an unknown value is unknown, too. If no bit of TRACE is unknown at the
end, no host and no start of the clock can change it. That is a proof, and not a sample.

| Questions | They have only one right answer, and for what |
|---|---|
| 984 | any host from clock cycle 330 on, and any start of the clock |
| 7 | any host that waits for the answer to GO, as play.py does, and any start of the clock |
| 1 | the first look on each clock cycle on which it can begin, one after the other, and any start of the clock |
| 5 | each start of the clock from 0.16 to 0.26 seconds after the reset, one after the other: 4,000,000 for each question, with the chip's RTL. play.py says GO in this time, or asks again |
| **3** | **They have more than one.** The program reads the clock, and for some starts another TRACE is the right one: for 4 of 100 in `seed68`, 3 of 100 in `seed575`, and 14 of a million in `seed1155` |

The clocks of the FPGA and of the Raspberry Pi are not the same, so CS# can go high a cycle sooner or later than 338. In the simulation nobody knows that either, from 330 to 346. For the
five both ends were tried, too, with 100,000 starts each. For the chip with the planted mistake (`--wrong 28`) the first three numbers are the same, and each of these answers is the one in
results/. The six that see the mistake are among them.

The last three are asked as before, but they do not count. The first board gave the most frequent answer to each. The 17 long ones are too long for such a proof. The chip's RTL has run each
of them eight times, always with another start of the clock and another host, and TRACE was the same: `build/acorn-4/ask/ask build/final/long.txt 6600001`, for example. At 115,200 baud CS#
is low for longer, and the clock stands somewhere else. The same questions have only one right answer there, and it is the same one (`--slow`).

All this was published on 2027-01-02, before the second board was touched. acorn-holly has to begin again with question zero, and that will be another line of the table.

```sh
cd fpga
git diff --stat f571e26 -- ../src top.v text_host.v self_test.v sram.v boards port.py test/behind_a_terminal.cpp      # says nothing: all of this was public before the first board
mkdir -p build/then && cp port.py build/then/ && git show f571e26:fpga/play.py > build/then/play.py                   # the play.py that has asked it
make BOARD=acorn build/acorn-4/sim-rtl/board && python3 experiments.py make build/final         # the whole board in simulation, and the questions. Two minutes
grep seed151 build/final/questions.txt > build/part.aa                # this one alone takes ten seconds. All 1,000 take eight minutes: split -l 125 build/final/questions.txt build/part.
for q in build/part.??; do (build/acorn-4/sim-rtl/board $q.port > /dev/null & sleep 2; python3 build/then/play.py $q $q.said --port $q.port --patience 40; kill $!) & done; wait
cat build/part.??.said | cut -d' ' -f1,3 | grep -v -w -e seed68 -e seed575 -e seed1155 | grep -v -x -F -f <(cut -d' ' -f1,3 results/2027-01-01-acorn-holly/answers.txt) || echo the same as the board
```

## Run it yourself

```sh
source <oss-cad-suite>/environment                  # Verilator, Icarus Verilog and cocotb, the release of 2026-12-10
cd fpga
python3 experiments.py make build/final             # questions.txt and expected.txt, about a minute
make BOARD=acorn build/acorn-4/ask/ask              # the chip's RTL alone. It answers the questions, too
build/acorn-4/ask/ask build/final/questions.txt > build/final/rtl.txt
python3 experiments.py judge build/final build/final/rtl.txt      # 977 right, and 20 of 20 planted mistakes found
python3 test/one_answer.py build/final              # has each of them only one right answer? Two minutes. With --every the last ones, too: an hour
python3 test/mistakes.py ask build/final 28         # the chip with mistake 28: build/final/wrong-28/expected.txt
python3 test/mistakes.py zero                       # a whole board in simulation: does question zero find a fault in the memory?
python3 test/wire.py                                # the same board, and the wire gets a character wrong that nobody reads back. Three minutes
make board-test                                     # the text port and the chip in simulation
```

The long ones take half an hour: `experiments.py long build/final --rtl build/acorn-4/ask/ask`. The bitstreams need the container: [boards/acorn.mk](boards/acorn.mk), and
[acorn.sha256](boards/acorn.sha256) has the command for each one. With a board: [how to load a file](https://docs.fpgas.online/en/latest/user/boards/acorn/load.html), then
`zero.py` and `play.py questions.txt answers.txt` there (they need only Python and [port.py](port.py)), and `experiments.py judge build/final answers.txt` at home.
