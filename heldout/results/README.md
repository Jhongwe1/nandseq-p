# Held-out protocols: the results

**All eight protocols that the public random number drew pass.** sigrok's decoders, which other people wrote for logic analyzers, read back from the
chip's pins what was sent. By the arithmetic that was [registered before the draw](../README.md#what-a-result-will-mean), 8 of 8 means, with 95 %
confidence, that 30 to 44 of the 44 protocols in the pool would pass.

**A stricter count gives 7 or 6.** For two of the eight, sigrok can't report every message in full, and the test does not ask it to: one command of
`em4305` and the last bit of four others, and the last step of `stepper_motor`. Count `em4305` as failed, and it is 7 of 8: at least 23 of the 44. Count
both as failed, and it is 6 of 8: at least 17. [What is missing, and why](#what-the-table-does-not-show).

The RTL, the tools and the documents were frozen before the draw. For each protocol, a new AI session (Claude Opus 5.6 in Claude Code) got
[one page of instructions](../prompt.md), this repository and the public specifications, and no help from a person.

| Protocol | What it is | Passed at attempt | Minutes | Instructions | Clock | The host sends | Heard back |
|---|---|---|---|---|---|---|---|
| [`stepper_motor`](stepper_motor/notes.md) | stepper motor drivers | 2 | 14 | [3](stepper_motor/stepper_motor.pio) | 40 MHz | 256 steps of 1 bit | yes |
| [`wiegand`](wiegand/notes.md) | card readers at doors | 1 | 20 | [12](wiegand/wiegand.pio) | 200 kHz | 16 cards of 32 bits | yes |
| [`aud`](aud/notes.md) | the trace port of SuperH chips | 2 | 19 | [31](aud/aud.pio) | 40 MHz | 32 jumps of 32 bits | at 1/3 speed |
| [`dali`](dali/notes.md) | lamps in buildings | 1 | 25 | [15](dali/dali.pio) | 192 kHz | 32 commands of 16 bits | yes |
| [`em4305`](em4305/notes.md) | RFID tags in pets: the reader | 5 | 71 | [31](em4305/em4305.pio), 2 lanes | 250 kHz | 84 commands of 16 to 56 bits | yes |
| [`jtag`](jtag/notes.md) | the debug port of most chips | 2 | 43 | [26](jtag/jtag.pio) | 40 MHz | 32 scans of 16 to 80 bits | at 1/8 speed |
| [`usb_signalling`](usb_signalling/notes.md) | USB at low speed: keyboards, mice | 1 | 23 | [17](usb_signalling/usb_signalling.pio) | 18 MHz | 64 packets of 8 to 88 bits | at 1/4 speed |
| [`ieee488`](ieee488/notes.md) | GPIB: laboratory instruments | 2 | 22 | [29](ieee488/ieee488.pio), 2 lanes | 40 MHz | 16 transfers of 56 bits | yes |

In the order of the draw. *Attempt*: of ten that were allowed. *Minutes*: the whole session, from reading the documents to the last line of its notes.
*Instructions*: the chip has 32, and four lanes to run them; where no number of lanes is given, it is one. *Clock*: the chip's clock is an input, at most
40 MHz. *The host sends*: the message, and what fills up a byte or a word; for `jtag` also the length of the scan. While the pins were recorded it sent
nothing else, except for `ieee488`: one write to a register, to start the program. *Heard back*: a second program heard the recorded wires on the
chip's input pins, and gave the host the same messages. That does not count.

The chip that I submit is a later version. On its RTL (`v2.0-rc1`) the same programs and tests give the same recordings of all pins, byte for byte.

## What the table does not show

- **`em4305`: sigrok does not report all that was sent, and the test was changed to say so.** A reader talks to this tag by switching its field off
  for a moment. When the field was on for more than 300 periods, sigrok takes the command for finished. Ten 1s in a row take longer, and the tag's
  datasheet allows them. So sigrok reports only the first 24 of the 50 bits of command 72. The last bit of four other commands is a 1: the field
  stays on, and sigrok can't see that bit either. Together that is 30 of 4,060 bits. The session saw it in what sigrok said at attempt 4. Then it
  changed the expected text and not the program: the recordings of attempts 4 and 5 are the same. The test also plays a tag that follows the datasheet,
  and that tag heard all 84 commands.
- **`stepper_motor`: sigrok reports 255 of the 256 steps.** It reports a step when the next one comes, so it never reports the last one. Attempt 1
  expected all 256 and failed. Now the expected text leaves the last step out, and only the test itself checks that it was sent.
- **`jtag`: one legal thing was taken out after attempt 1.** A scan may pause and then go on. sigrok's decoder counts one bit too many each time that
  happens, so now every scan that pauses ends there. The program can go on, but only the session's own model of a JTAG device has checked that. sigrok
  also does not report the state after the last clock. Every scan is complete by then.
- **Three sessions knew something about the decoder from their training.** `ieee488` took three details of the expected text from memory: small
  letters in raw bytes, the name `TAB`, and when the mark of the last byte begins. `stepper_motor` remembered when a step is reported, and says that it
  did not use that. `em4305` remembered vaguely that the decoder looks at edges. All sessions say that they opened no decoder's source, and a search
  through their logs found nothing else.
- **`dali`: the second set of data was not new.** The session had printed both sets before its attempt, to count the questions in them.
- **Four did not run at 40 MHz.** `dali`, `wiegand` and `em4305` are slow protocols, and the simulation only does 13,000 to 20,000 clock cycles a second,
  so they got a slow clock. At 40 MHz the clock dividers change and the programs stay. Only `dali` tried that, with one frame. `usb_signalling` ran at
  18 MHz, a multiple of USB's 1.5 Mbit/s.
- **`usb_signalling` sends packets, and that is not yet a USB device.** Full speed (12 Mbit/s), a bus reset and the keep-alive were not sent.

## Where each one got stuck

- `stepper_motor`: attempt 1, on the last step, as above.
- `wiegand`: nowhere. Only the first simulation was slow, 94 seconds, so the clock went from 1 MHz down to 200 kHz.
- `aud`: attempt 1 expected `0x611850f6`, and sigrok writes `0x611850F6`.
- `dali`: nowhere on the chip. The test bench, which plays the lamps, had three timing bugs before its first full run.
- `em4305`: attempts 1 to 3 gave sigrok a wire that says if the field is on. It wants the 125 kHz of the coil itself. At attempt 4 it read the commands,
  but their expected words were guesses.
- `jtag`: attempt 1 had three wrong guesses about how sigrok reports a scan, and the scans that go on.
- `usb_signalling`: nowhere. Two labels of the program needed other names, see below.
- `ieee488`: attempt 1 expected `[D2]`, and sigrok writes `[d2]`.

Eight attempts failed, in five protocols, and none of them on something that the chip can't do. In `stepper_motor`, `aud` and `ieee488` the chip was
right at attempt 1: both recordings are the same, byte for byte, and only the expected text changed. The hashes are in `attempts.jsonl`.

## What the documents should have said

Every session had to write down what this repository should have told it. These came up more than once:

| | Who |
|---|---|
| [formats.txt](../formats.txt) has one example of each text. It does not show small or capital letters in hex numbers, how long a text lasts, where a decoder starts, or what the wire has to carry. Every failed attempt has to do with this | 7: all but wiegand |
| A label can't be named `next`, `zero`, `one` or `clear`: they are words of the PIO language. No document lists them, and the assembler only says "unknown instruction" or "expected a value". `jmp pin, one` even assembles, and jumps to address 1 | 6: all but stepper_motor, jtag |
| `isa.execctrl(jmp_pin=...)` also moves the end of the loop to 31, and `load_frames` merges that into the program's own `.wrap`: the lane runs past the end. The example `listen` in [test_controls.py](../controls/test_controls.py) has this mistake, and works only because empty memory reads `jmp 0` | 5: wiegand, aud, dali, em4305, ieee488 |
| [prompt.md](../prompt.md) does not say how to draw a length, or a field that follows from the others, or what the smallest message is | 3: aud, jtag, usb_signalling |
| How slow the simulation is. A slow protocol should start with a slow clock | 3: wiegand, dali, em4305 |
| [The rules](../README.md) don't say what to do when a decoder can't report a message, or misreads a legal signal | 2: stepper_motor, jtag |
| The `uo_out` pins are low from reset until a program sets them. A wire that rests high belongs on a `uio` pin with a pull-up | 2: wiegand, ieee488 |

None of this has been changed: the other 36 protocols get the same documents and tools (rule 2).

## Judge them again

On Ubuntu 26.04 with `iverilog`, `sigrok-cli` and `pip install -r test/requirements.txt`, one to five minutes for each:

```sh
python3 heldout/results/again.py dali
```

It takes a new clone at the commit of the draw, adds only the published files, and starts the judge. It also compares the recording with the
published one and with the later chip's, and runs the listener. [CI](../../../../actions/workflows/heldout-results.yaml) does that for every protocol.
[table.py](table.py) makes the table above from the files.

In each folder: the program, the test, `notes.md`, the log of all attempts, and `samples.sr`, the recording, which
[PulseView](https://sigrok.org/wiki/PulseView) opens.

What this can't show is on [the page of the rules](../README.md#what-a-result-will-mean), written before the draw. In short: it is a simulation, and a decoder
that reads a signal does not say that it meets the standard.
