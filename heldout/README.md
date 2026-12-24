# Held-out protocols: registered before the draw

**The claim under test:** this chip can send protocols that its design never considered. A new program
is enough; the silicon stays as it is.

Protocols that we pick ourselves can't show that. So a public random number picks eight, from a list
we did not write, at least 48 hours after this page is public. Each one is then programmed on the
frozen RTL and judged by somebody else's decoder. We publish all eight results, failures included.

## The draw

**Pool.** [sigrok](https://sigrok.org) is an open-source logic analyzer project. Its newest release,
libsigrokdecode 0.5.3, has 111 protocol decoders, and 60 of them read wires directly. Five rules take
16 out. The other 44 are the pool: [pool.txt](pool.txt), with every reason in [pool.csv](pool.csv).

| Out | Why | Which |
|---|---|---|
| 6 | measuring tools: sigrok tags them `Util` | counter, guess_bitrate, jitter, parallel, signature, timing |
| 4 | this repository already has a program that sends it | ir_nec, onewire_link, pwm, rgb_led_ws281x |
| 3 | the chip already speaks it; these are the judge's controls | i2c, spi, uart |
| 2 | sigrok has no test for it, so nothing shows that the decoder works | iec, morse |
| 1 | needs 16 wires, and the lanes drive 15 | gpib |

If a rule does not clearly apply, the decoder stays in. Speed takes none out: the chip's clock is an
input, so a test may run the chip slower than 40 MHz.

**Random number.** [drand](https://docs.drand.love) is a public service run by independent organisations. Its
`quicknet` chain publishes a random number every 3 seconds, and no single operator can know one early.
We use round 35218612, due 2026-12-28 12:00 UTC.

**Rule.** For each name, take the SHA-256 of the round's randomness followed by the name. The eight
smallest are drawn. By hand, for one name: `printf '%s%s' "$RANDOMNESS" can | sha256sum`.
[draw.py](draw.py) does all 44. Test vector: round 1000 would draw cec, aud, mdio, seven_segment,
flexray, ir_rc5, st7735 and t55xx.

**48 hours.** If GitHub's [activity log](https://github.com/Jhongwe1/nandseq-p/activity) shows this page public
for less than 48 hours before the round, this registration is void and we register again, with a
later round. There is no other registration.

## The judge

[judge.py](judge.py) gives sigrok the levels on the chip's pins, one sample per clock cycle, from a simulation of
the RTL. Where a protocol has a second device, the test bench plays it. A protocol passes only if the
decoder reports exactly what was sent: the same texts in the same order, nothing missing, nothing
extra, and no error or warning. `pool.csv` fixes now, for the whole pool, which outputs of a decoder are
compared (every field of a message, and the marks that frame it) and which count as errors. Their
order is fixed too: by first sample, last sample and kind, so one recording always gives one verdict.

The data comes from the same random number, so no program can be tuned to it in advance: at least 16
messages, and at least 64 random bits sent by the chip. Each attempt runs the test twice, the second time
with other data, so a list of answers copied from the decoder fails.

We checked the judge first:

- **It accepts good signals.** Raspberry Pi's own UART, SPI and I2C programs ran through the chip's pins.
  sigrok read back all 64 UART bytes, 64 SPI bytes and 153 I2C events.
- **It rejects bad ones.** We damaged those recordings, or the list of what was sent, in 14 ways: a bit
  inverted, a stop bit low, a clock pulse missing, a byte cut off or sent twice, two events swapped,
  and so on. All 14 failed.
- **It works for all 44 decoders.** sigrok keeps captures of real devices, and what its decoders should
  say about them. Through this judge, all 186 give exactly that. With two entries swapped, one missing,
  one too many or one changed, it rejects all 851 lists.

To repeat the first two on Ubuntu 26.04: install `iverilog`, `sigrok-cli` and `test/requirements.txt`,
then `make -C heldout controls`. The third is [captures.py](controls/captures.py).

## The rules

1. **The RTL is frozen** at tag `v1.2-rc1`. These five files do not change ([rtl.sha256](rtl.sha256)):
   ```
   78428bc47b727edf4feb2b2a3853ea3d731dc0fe8c16df513940327904e43bc7  src/nandseq_core.v
   ca05f3d11f0087a0b7bbe3f157b926d3a261061132d6b992b8ff2e81f0caefe5  src/nandseq_fifo.v
   ec340ec364ded77c05f1cfa3a7ca07627a76ef21b482cd6176cb543f086e680b  src/nandseq_host_spi.v
   f318d9941438d36dde65291271b4556de9e87d1ed3c1523eb77e24615b903286  src/nandseq_lane.v
   80001149d0b32a4199b28cdb71a7415b798607dbad5e6a19c738a658b4c26e3d  src/project.v
   ```
   The chip that we submit may be a later version: bugs fixed, more units around these files, other settings
   for the physical flow. The trial runs on these files as they are. If the submitted RTL differs, we run the
   eight programs on it too, and say what changed.
2. **So are the tools**: the assembler, host library and documents of this commit. If a bug in one of them
   stops a protocol, that protocol fails. A rerun after the fix is listed apart.
3. **A new AI session writes each protocol**: Claude Opus 5.6 in Claude Code, started with
   [prompt.md](prompt.md). It gets this repository, the decoder's help text, examples of its output
   ([formats.txt](formats.txt)) and public specifications. It may not see the decoder's source, sigrok's tests,
   another session's work, or a PIO program for that protocol. No human writes or corrects its code.
4. **Ten attempts.** Every run of the judge is an attempt, and logs itself. After ten, the protocol has failed.
5. **The chip does the protocol.** The host sends the message: the fields that the specification names,
   checksum included. Clocks, line code, stuffed bits, framing and gaps come from the program on the
   chip. If the host does more, the result is listed as *pass with host coding* and not counted.
   Playing back a waveform (more than one FIFO bit per wire and bit time) is a fail. The attempt log
   says how many bits the host fed the chip.
6. **No swaps.** What is drawn stays drawn. If the chip can't do it, it fails, and we say why.
7. **The end is 10 January 2027.** By then we publish all eight, each with its program, test, recording and
   attempt log. What has not passed by then has failed.

After the eight, if there is time, we go on with the other 36: rules 1 to 6, in the order of the same draw
(smallest SHA-256 first). Every one that we start is listed, passed or failed, apart from the eight. They do
not change the result of the eight.

Reported too, but not counted: when a protocol passes, the same session writes a second program that
hears the recorded wires on the chip's input pins and hands the host the same message.

## What a result will mean

If *k* of the 8 pass, then with 95 % confidence this many of the 44 would pass under the same rules
(exact, hypergeometric; `draw.py --interval`):

| *k* | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|---|
| of 44 | 0–14 | 1–21 | 2–27 | 5–31 | 8–36 | 13–39 | 17–42 | 23–43 | 30–44 |

So even 8 of 8 only says "at least 30 of these 44". It says nothing about protocols outside the pool.

**What this can't show.** It is a simulation, and sigrok sees logic levels, not voltages. It also accepts
timing that a standard may not: a pass means "a decoder reads it", not "it meets the standard". The judge
trusts the test: one that reaches into the simulated chip, rewrites the recording or moves a wire for the
chip could pass. So every test is public, and the attempt log says who moved each wire. The AI
may have seen PIO programs or sigrok's source in its training; we can't rule that out. Claude
also wrote the chip, these scripts and this page; the author reviewed this page and the prompt. That is
why the list, the random number and the decoders come from others.
