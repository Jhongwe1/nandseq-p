# Formal proofs

The properties live in the RTL itself, under `` `ifdef FORMAL ``, next to the logic they talk about.
SymbiYosys proves each one by k-induction: it holds after reset and in every reachable state, for
every input sequence, not only for the inputs a test happened to try. Each proof also has a cover
task that reaches the interesting states, so no property passes because its condition can never
happen.

| Proof | Property | Why it matters |
|---|---|---|
| `core.sby` | **P1. The prefetch is invisible.** For every lane, the prefetched instruction register equals the memory word at the lane's PC, after every edge, with all four lanes running and the host writing the memory at any time. | The prefetch exists only to take the instruction memory's read multiplexer out of the execute path (timing). It must never change what a lane runs. The differential test checks this every simulated cycle; this proof covers the cycles no test reaches, such as a host write to the word a lane is about to fetch. |
| `lane.sby` | **P2. The early tick is the tick.** The registered tick equals "enabled and divider = INT − 1", including INT = 0 (65536). | The same timing fix, for the clock divider. A wrong tick would shift every protocol's timing by a cycle. |
| `fifo.sby`, `lane.sby` | **P3. FIFOs never overflow, and data loss is never silent.** Level ≤ 4 and the pointers agree with the level; every push is stored unless the FIFO is full and nothing leaves on the same edge; a host push that is dropped sets TXOVER; a lane never pushes into a full RX FIFO. | The ISA promises that data loss is never silent (docs/isa.md 10.4). A host that streams data to a protocol must be able to trust the flags. |
| `core.sby` | **P4. Quiet until told.** Until the host enables a lane, forces an instruction, inverts a pad's output enable or sets up the trigger, no bidirectional pin is driven and every output pin stays 0. | The chip loses all state when Tiny Tapeout deselects it, and comes back from reset every time. Whatever is wired to its pins (a NAND chip, a sensor) must never see the chip fight it before the host has set it up. |
| `host_spi.sby` | **P5. No write unless selected.** The host port writes no register, pops no RX word and asks for no word of BUF unless CS_N was low on the cycle before. The one exception is what the data plane asks it to write or to pop. | Noise on SCK or MOSI while the chip is not selected cannot change its state. |
| `v12.sh`, `v12.sby` | **P7. Without BUF, v1.2** (v2, docs/isa.md 14.1). A chip built without BUF is v1.2 for every input sequence, but for the number in `ID` (`v12.sh`: the lanes, the core and everything around it are each proven equal to those of tag `v1.2-rc1`). In a chip with BUF, as long as no frame starts with one of BUF's two commands and none names a register from 0xB0 to 0xBF, the host port with the whole data plane behind it does on every cycle what the port without BUF does: the same MISO, the same register writes and pops for the core. The SRAM is never accessed (`v12.sby`). | v2 adds units to a chip that is already verified. Whatever was shown for v1.2 still holds as long as nobody uses the new parts. |
| `core.sby` | **P6. One power cut per arming.** Once the trigger's pulse has ended, the trigger stays done, and its pin inactive, until the host or a script writes TRIG_CTRL. | The trigger cuts a device's power in power-loss experiments (docs/isa.md 9.3). A program that loops, or a bus match that hits again, must never cut it a second time in one run: the experiment would record one cut and the device would have seen two. The property also covers the pin: the flip-flop behind it always holds what the trigger's state asks for (docs/isa.md 4). |
| `dp.sby` (`same_cycles.sv`) | **P8. Same image, same cycles** (v2). Two copies of the host port and the data plane run the same script from the same state, any state, while their two hosts send whatever they like except STOP. On every cycle until the script ends, the core gets the same register writes and the same RX pops from both, and BUF, the units' registers and TRACE stay the same. | An experiment that cuts the power on a chosen cycle is worth something only if it can be repeated. This says that a host which is late, chatty or faulty cannot move a single cycle of it. The proof found two holes that the tests had missed: a script could store the LOST bit, which is about the host, into BUF; and a read of the host that was still waiting could have turned into a write. It does not cover lane programs that read pins 16-18, the host's own SPI pins. |
| `dp.sby` (`host_waits.sv`) | **P9. The host gets its word of BUF in time** (v2). However busy the units are, an access of the host to BUF waits 12 clock cycles at most. | The units go first, so without a bound the host could read an old word and never know. The port needs the word 64 cycles after it asks, at the fastest SCK that can read. 12 is exact: with a limit of 11 there is a counterexample. |
| `lane_v12.py` | **A lane is still v1.2-rc1.** Every output of a lane and the next value of every register is the same as with `nandseq_lane.v` of tag `v1.2-rc1`, from any state and for any input. Both files must have the same registers with the same reset values, so what is left is logic without a state, and ABC compares it output by output. The four lanes differ in their number, and each is compared. `lane_v12.py --bugs` puts 18 mistakes into the lane, one at a time: the proof fails for each. | In v2 the instructions of a lane share the logic that moves bits: one rotator for IN and OUT, one value for OUT, MOV and SET. A lane is a quarter smaller, and four of them find room beside the SRAM. It must not do anything else. |
| `core_v12.sh` | **The core is still v1.2-rc1**, but for the number in `ID`. Every output of the core, every signal it gives a lane and every register is the same as in the RTL of tag `v1.2-rc1`, in every cycle, for every input sequence. The script first puts the new number into the tag's file, and stops if that changes more than the one line. `core_v12_bugs.sh` puts ten wrong words into the core, one at a time: the proof fails for each. | After that tag the output pins got flip-flops of their own. That removes glitches within a cycle, and must not move anything to another cycle. And `ID` reads 2.0 now, which must be the only thing a host can tell. |

The resets are asynchronous (`src/project.v`, `docs/isa.md` D10). SymbiYosys's default `async2sync`
models a low `rst_n` as clearing a flop's output in the same step, so the properties that compare a
value with the step before (P3: the FIFO level, and TXOVER) or with a flop that only a clock edge
clears (P6) also require `rst_n` high in the step they check.

The lane proof assumes what the core guarantees every lane: at most one host write per cycle
(CTRL carries EN, RESTART and CLKDIV_RESTART together), and an RX read either pops or reports an
empty read. The core proof uses no such assumption: there the bus inputs are free.

## Run

With [OSS CAD Suite](https://github.com/YosysHQ/oss-cad-suite-build) (SymbiYosys, Yosys, Yices, Bitwuzla):

```sh
cd formal
sby -f fifo.sby
sby -f lane.sby
sby -f host_spi.sby
sby -f core.sby        # all four lanes; about 20 seconds
sby -f v12.sby         # about 25 seconds, for the cover task
sby -f dp.sby          # about 30 seconds
./v12.sh               # runs lane_v12.py and core_v12.sh too; needs the tag v1.2-rc1; one or two minutes, most of it for the lanes
./lane_v12.py --bugs   # does lane_v12.py notice a mistake? two minutes
./core_v12_bugs.sh     # does core_v12.sh notice a wrong word? one or two minutes
```

Each `sby` prints `DONE (PASS, rc=0)` for its `prove` and `cover` tasks, `v12.sh` prints
`is proven equal` for each of the four lanes and then `Equivalence successfully proven!` twice, and the last two end with
`18 of 18 caught` and `10 of 10 caught`. CI runs all of them on every push.

## Depths

`prove` uses k-induction: depth 4 (FIFO, lane, SPI port) and 3 (core, `v12`, P8) are enough because every
property above is inductive at that depth with the others as lemmas. P9 needs 24, as it is about a number of
cycles. Both proofs of `dp.sby` start from any state at all, not only from those a reset leads to. `cover`
depths are long enough to reach each cover statement: 16 for the FIFO, 24 for the lane, 80 for the SPI port
(one whole frame), 90 for `v12`, 8 for the core, 30 and 24 for `dp`.
