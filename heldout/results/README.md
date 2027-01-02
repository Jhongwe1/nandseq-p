# Held-out protocols: the results

**All 44 protocols pass.** Other people made the list: these are the protocols that [sigrok](https://sigrok.org), a free logic analyzer, reads from wires,
[but for 16](../README.md#the-draw). The chip had never spoken one of them, and its design was finished before the first one began. For each, a new AI
session wrote a program, and sigrok had to read back from the chip's pins what was sent. Eight were drawn in public. They are the result that was
registered, and they come first. [The other 36](#the-other-36) follow.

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

In `em4100` one wire may be one sample early or late: the field of the reader, which the test moves and not the chip. It moves at the clock edge at which
the recorder takes its sample, and Icarus Verilog 12 (Ubuntu 26.04) and 14 (the published recording) put the two in another order. All other pins are the
same.

In each folder: the program, the test, `notes.md`, the log of all attempts, and `samples.sr`, the recording, which
[PulseView](https://sigrok.org/wiki/PulseView) opens.

What this can't show is on [the page of the rules](../README.md#what-a-result-will-mean), written before the draw. In short: it is a simulation, and a decoder
that reads a signal does not say that it meets the standard.

## The other 36

**The other 36 pass too.** After the eight the rest of the pool followed, in the order of the same draw: the same frozen RTL, tools and documents, the same
page of instructions, ten attempts, and a new AI session for each. [The rules](../README.md#the-rules) said before the draw that every one that is started
is listed here, passed or failed, and that none of them changes the result of the eight.

This is not a sample any more. It is the whole pool, so there is no interval to compute: all 44 work with a new program, on a chip whose design was
finished before. The pool is sigrok's list, not mine. sigrok has 60 decoders that read wires, and 16 of them were taken out before the draw, [each with its
reason](../README.md#the-draw): most are measuring tools, or the chip spoke them already. About protocols that sigrok does not know, this says nothing.

**Three ways to count.** A PASS says that sigrok reported what the test expected. That can be less than it sounds.

| Count | The eight | The other 36 |
|---|---|---|
| The judge says PASS | 8 | **36** |
| Strict: sigrok can report all that was sent | 6 | **34** |
| Strictest: and nothing legal was left out because of sigrok, and the content of the expected text never had to be corrected | 5 | **16** |

- Not in the strict count: `em4305`, `stepper_motor`; `z80`, `graycode`.
- Not in the strictest either, because something legal is missing: `jtag`; `qi`, `lpc`, `dmx512`, `can`, `ps2`, `sdcard_sd`, `ook`, `st7735`.
- Nor these, because the expected text got another content: `ir_rc6`, `ir_rc5`, `swim`, `flexray`, `sda2506`, `mdio`, `avr_pdi`, `t55xx`, `spdif`,
  `seven_segment`.

The strict count is the one that gives the eight "7 or 6" at the top of this page. The strictest is new here, and the eight have to stand it as well:
`jtag` falls out, because its test left out scans that pause and go on. If only small and capital letters had to be corrected, a protocol stays in: `aud`,
`ieee488`, `usb_power_delivery` and `ac97`. The reasons for all the others are [below](#what-this-table-does-not-show).

In none of the 36 did the host do the chip's work ("pass with host coding"). In `swd` it loaded a second program while the pins were recorded, and [the
rules don't say if it may](#the-host-loads-a-second-program-swd). In three the real bus is more than the chip can do: `z80` lacks 14 of its 29 wires, and
`lpc` and `ac97` ran slower than the real thing.

| Protocol | Try | Speed |
|---|---|---|
| [`ir_rc6`](ir_rc6/notes.md)<br>infrared remote controls | 2 | 1.12&nbsp;kbit/s |
| [`ir_rc5`](ir_rc5/notes.md)<br>infrared remote controls, the older code | 3 | 562&nbsp;bit/s |
| [`microwire`](microwire/notes.md)<br>small EEPROMs | 1 | 250&nbsp;kHz, up to 1&nbsp;MHz |
| [`swim`](swim/notes.md)<br>the debug port of STM8 chips | 2 | 364&nbsp;kbit/s, up to 800&nbsp;kbit/s |
| [`qi`](qi/notes.md)<br>wireless charging: the phone | 3 | 2&nbsp;kbit/s |
| [`lpc`](lpc/notes.md)<br>the slow bus of a PC's mainboard | 4 | **10&nbsp;MHz, not 33&nbsp;MHz** |
| [`flexray`](flexray/notes.md)<br>control units in cars | 2 | 10&nbsp;Mbit/s |
| [`dmx512`](dmx512/notes.md)<br>stage lighting | 3 | 250&nbsp;kbit/s |
| [`sda2506`](sda2506/notes.md)<br>an EEPROM by Siemens | 2 | 66.7&nbsp;kHz, up to 133&nbsp;kHz |
| [`z80`](z80/notes.md)<br>the Z80's bus: the processor | 2 | **4&nbsp;MHz, with pauses** |
| [`mdio`](mdio/notes.md)<br>registers of Ethernet chips | 2 | 2.5&nbsp;MHz |
| [`dcf77`](dcf77/notes.md)<br>the time signal for radio clocks | 1 | 1&nbsp;bit/s |
| [`avr_pdi`](avr_pdi/notes.md)<br>programming an XMEGA chip | 2 | 2.5&nbsp;MHz, up to 10&nbsp;MHz |
| [`maple_bus`](maple_bus/notes.md)<br>SEGA's Dreamcast: the console | 1 | 2&nbsp;Mbit/s |
| [`can`](can/notes.md)<br>control units in cars | 2 | 500&nbsp;kbit/s, up to 1&nbsp;Mbit/s |
| [`dsi`](dsi/notes.md)<br>lamps in buildings, older than DALI | 1 | 1,200&nbsp;baud |
| [`t55xx`](t55xx/notes.md)<br>RFID cards: the reader | 5 | 125&nbsp;kHz |
| [`em4100`](em4100/notes.md)<br>RFID cards: the card | 2 | 1.95&nbsp;kbit/s |
| [`swd`](swd/notes.md)<br>the debug port of ARM chips | 1 | 500&nbsp;kHz |
| [`tdm_audio`](tdm_audio/notes.md)<br>eight channels of sound on one wire | 1 | 1.02&nbsp;MHz |
| [`mcs48`](mcs48/notes.md)<br>the 8048 reads its program: the processor | 1 | 10&nbsp;MHz, up to 11&nbsp;MHz |
| [`spdif`](spdif/notes.md)<br>digital sound between hi-fi devices | 4 | 3.07&nbsp;Mbit/s |
| [`seven_segment`](seven_segment/notes.md)<br>displays with seven segments | 2 | 5,000 digits/s |
| [`usb_power_delivery`](usb_power_delivery/notes.md)<br>USB-C: how much voltage and current | 2 | 300&nbsp;kbit/s |
| [`ps2`](ps2/notes.md)<br>keyboards: the keyboard | 2 | 12.5&nbsp;kHz, up to 16.7&nbsp;kHz |
| [`sdcard_sd`](sdcard_sd/notes.md)<br>SD cards, the command wire only | 3 | 400&nbsp;kHz, up to 25&nbsp;MHz |
| [`ook`](ook/notes.md)<br>a rain gauge's radio | 2 | 1.02&nbsp;kbit/s |
| [`am230x`](am230x/notes.md)<br>a humidity sensor: the sensor | 1 | 13.2&nbsp;kbit/s |
| [`tlc5620`](tlc5620/notes.md)<br>a digital-to-analog converter | 1 | 800&nbsp;kHz, up to 1&nbsp;MHz |
| [`rc_encode`](rc_encode/notes.md)<br>garage doors, radio sockets | 1 | 312&nbsp;bit/s |
| [`cec`](cec/notes.md)<br>remote control through an HDMI cable | 1 | 417&nbsp;bit/s |
| [`st7735`](st7735/notes.md)<br>small colour displays | 5 | 10&nbsp;MHz, up to 15&nbsp;MHz |
| [`graycode`](graycode/notes.md)<br>a rotary encoder: the encoder | 1 | 3,906 steps/s, up to 4,267 steps/s |
| [`i2s`](i2s/notes.md)<br>sound from chip to chip | 2 | 2.5&nbsp;MHz |
| [`miller`](miller/notes.md)<br>NFC: the reader | 1 | 106&nbsp;kbit/s |
| [`ac97`](ac97/notes.md)<br>sound in PCs: the controller | 2 | **1.23&nbsp;MHz, not 12.3&nbsp;MHz** |

In the order of the draw. *Try*: the attempt that passed, of ten. *Speed*: the bit rate or the clock of the bus, measured in the recording. What is
**bold** is not as in the real thing. "Up to" is what the standard or the data sheet allows as well. [More about the speeds](#speed).

<details>
<summary>The other columns: minutes, instructions, clock, what the host sent, and if the chip heard it back</summary>

| Protocol | Minutes | Instructions | Clock | The host sends | Heard back |
|---|---|---|---|---|---|
| [`ir_rc6`](ir_rc6/notes.md) | 24 | [30](ir_rc6/ir_rc6.pio), 2 lanes | 324 kHz | 20 frames of 24 to 40 bits | yes |
| [`ir_rc5`](ir_rc5/notes.md) | 46 | [15](ir_rc5/ir_rc5.pio), 2 lanes | 432 kHz | 16 commands of 32 bits | yes |
| [`microwire`](microwire/notes.md) | 37 | [30](microwire/microwire.pio) | 40 MHz | 64 instructions of 8 to 24 bits | yes |
| [`swim`](swim/notes.md) | 130 | [32](swim/swim.pio), 4 lanes | 40 MHz | 16 commands of 8 to 1,336 bits | yes |
| [`qi`](qi/notes.md) | 124 | [31](qi/qi.pio) | 200 kHz | 16 packets of 24 to 144 bits | yes |
| [`lpc`](lpc/notes.md) | 64 | [31](lpc/lpc.pio) + 2, 2 lanes | 40 MHz | 32 reads of 32 to 64 bits | at 1/2 speed |
| [`flexray`](flexray/notes.md) | 34 | [30](flexray/flexray.pio) | 40 MHz | 32 frames of 256 to 1,952 bits | at 1/4 speed |
| [`dmx512`](dmx512/notes.md) | 40 | [18](dmx512/dmx512.pio) | 4 MHz | 16 packets of 4,104 bits | yes |
| [`sda2506`](sda2506/notes.md) | 57 | [25](sda2506/sda2506.pio) | 400 kHz | 32 operations of 16 to 24 bits | yes |
| [`z80`](z80/notes.md) | 51 | [32](z80/z80.pio) | 40 MHz | 79 instructions of 8 to 56 bits | at 1/4 speed |
| [`mdio`](mdio/notes.md) | 26 | [23](mdio/mdio.pio) | 40 MHz | 38 frames of 32 bits | yes |
| [`dcf77`](dcf77/notes.md) | 27 | [21](dcf77/dcf77.pio) | 640 Hz | 32 minutes of 57 bits | yes |
| [`avr_pdi`](avr_pdi/notes.md) | 44 | [30](avr_pdi/avr_pdi.pio) | 40 MHz | 173 instructions of 8 to 488 bits | at 1/4 speed |
| [`maple_bus`](maple_bus/notes.md) | 43 | [31](maple_bus/maple_bus.pio) | 40 MHz | 16 frames of 488 to 7,912 bits | yes |
| [`can`](can/notes.md) | 89 + 47 | [22](can/can.pio) | 40 MHz | 32 data frames of 40 to 120 bits | yes |
| [`dsi`](dsi/notes.md) | 17 | [9](dsi/dsi.pio) | 120 kHz | 32 frames of 8 bits | yes |
| [`t55xx`](t55xx/notes.md) | 53 | [19](t55xx/t55xx.pio), 2 lanes | 250 kHz | 24 commands of 8 to 72 bits | yes |
| [`em4100`](em4100/notes.md) | 33 | [30](em4100/em4100.pio), 2 lanes | 1 MHz | 17 frames of 64 bits | yes |
| [`swd`](swd/notes.md) | 105 + 131 + 201 | [49](swd/swd.pio) in two loads, 2 lanes | 40 MHz | 65 transfers of 8 to 40 bits | yes |
| [`tdm_audio`](tdm_audio/notes.md) | 24 | [12](tdm_audio/tdm_audio.pio) | 24.576 MHz | 16 frames of 128 bits | at 1/2 speed |
| [`mcs48`](mcs48/notes.md) | 26 | [12](mcs48/mcs48.pio) | 40 MHz | 32 fetches of 16 bits | at 1/4 speed |
| [`spdif`](spdif/notes.md) | 42 | [32](spdif/spdif.pio) | 36.864 MHz | 400 subframes of 32 bits | yes |
| [`seven_segment`](seven_segment/notes.md) | 31 | [30](seven_segment/seven_segment.pio) + 2, 2 lanes | 8 MHz | 64 characters of 8 bits | yes |
| [`usb_power_delivery`](usb_power_delivery/notes.md) | 117 | [30](usb_power_delivery/usb_power_delivery.pio) + 30, 4 lanes | 38.4 MHz | 20 messages of 48 to 272 bits | yes |
| [`ps2`](ps2/notes.md) | 24 | [23](ps2/ps2.pio) | 10 MHz | 32 bytes of 8 bits | yes |
| [`sdcard_sd`](sdcard_sd/notes.md) | 53 | [22](sdcard_sd/sdcard_sd.pio) | 8 MHz | 64 commands of 48 bits | yes |
| [`ook`](ook/notes.md) | 17 | [27](ook/ook.pio) | 114.688 kHz | 16 messages of 88 bits | yes |
| [`am230x`](am230x/notes.md) | 32 | [24](am230x/am230x.pio) | 40 MHz | 16 readings of 40 bits | yes |
| [`tlc5620`](tlc5620/notes.md) | 18 | [6](tlc5620/tlc5620.pio) | 40 MHz | 64 words of 32 bits | yes |
| [`rc_encode`](rc_encode/notes.md) | 21 | [20](rc_encode/rc_encode.pio) | 100 kHz | 16 code frames of 32 bits | yes |
| [`cec`](cec/notes.md) | 57 | [30](cec/cec.pio) | 100 kHz | 64 messages of 16 to 144 bits | yes |
| [`st7735`](st7735/notes.md) | 36 | [10](st7735/st7735.pio) | 40 MHz | 128 bytes of 16 bits | at 1/8 speed |
| [`graycode`](graycode/notes.md) | 26 | [19](graycode/graycode.pio), 2 lanes | 250 kHz | 512 steps of 1 bit | yes |
| [`i2s`](i2s/notes.md) | 31 | [16](i2s/i2s.pio) | 40 MHz | 64 words of 32 bits | at 1/2 speed |
| [`miller`](miller/notes.md) | 24 | [27](miller/miller.pio) | 13.56 MHz | 32 frames of 32 bits | yes |
| [`ac97`](ac97/notes.md) | 127 + 102 | [31](ac97/ac97.pio), 4 lanes | 39.3216 MHz | 24 frames of 64 to 192 bits | at 1/2 speed |

*Minutes*: two or three numbers are as many sessions, and [all but the last broke off](#four-sessions-that-broke-off). *Instructions*: "+ 2" are two more
in the same file that the host has a lane run once, before the start. They take no room in the chip's memory. Five tests give a lane one to three such
instructions of their own, to set a pin or a register. The chip holds 32 at a time, so the 49 of `swd` [come in two
loads](#the-host-loads-a-second-program-swd). *Clock*: the chip's, not that of the bus. *The host sends*: while the pins were recorded it sent nothing
else, except for `z80` one more transfer, and for `swd` the second program. *Heard back*: as with the eight, and it does not count.

</details>

On the RTL of the later chip (`v2.0-rc1`) these 36 give the same recordings of all pins as well, byte for byte.

## What this table does not show

### sigrok can't report all that was sent: 2 protocols

- **`z80`: no address is checked by sigrok.** The chip plays the processor. That has 16 address wires, and the chip has 15 outputs in all, so only A0 and
  A1 are connected. With these two sigrok gives no address, and only the test checks them. sigrok also names a transfer only when the next one comes. So
  the test sends one more at the end, and the expected text leaves it out. Which transfers an instruction needs, the host decides, as a CPU would know it;
  the chip makes each transfer. For three instructions sigrok writes something else than Zilog's manual. None of them was drawn; a draw with one of them
  would have failed.
- **`graycode`: sigrok does not report the last position.** It reports a position when the shaft leaves it. So only the test knows if the last of the 512
  steps went forward or back. And one of the eight wires, line 6, never moves in the recording, because the shaft does not turn that far.

### Something legal is missing, because sigrok misreads it or crashes: 8 protocols

- **`qi`: 16 packets, not 32, and two edges that the specification does not draw.** At attempt 2 the decoder crashed on a valid packet, in the second set
  of data. So the test went down to 16, the fewest that the rules allow. A longer test would crash it again. The edges: after an even number of bytes no
  edge ends the last bit, and the decoder drops the whole byte. So the chip switches once more before and after such a packet. The bits and their times
  stay the same, but it is a concession to this decoder, and no real charger has read it.
- **`lpc`: reads only, and no margin for a real device.** sigrok expects the fields of a write in the order of a read, and exactly one clock of SYNC. So
  writes and wait states are not in the recording. The program can do them: after it, 32 more cycles of all kinds run, and only the test's own device
  checks those. LFRAME# goes high exactly at the clock edge where a device must still find it low, because sigrok wants that. The notes name the line to
  change for a real one.
- **`dmx512`: no packet shorter than 512 slots, and no slots without a pause between them.** sigrok counts to 512 in any case, and misses a start bit that
  comes right after a stop bit.
- **`can`: no remote frames.** They have no data bytes, and sigrok reads some all the same. The program can send them: eight follow after the recording,
  and only the test's second node checks those.
- **`ps2`: the PC always holds the clock low after a byte.** A PC may also leave the clock alone, and then sigrok loses its place.
- **`sdcard_sd`: what comes after CMD4, CMD15 and CMD55 was not free.** A card does not answer the first two. sigrok waits for an answer and is one frame
  behind from then on, so the test lets CMD0 follow. A second CMD55 crashes the decoder (attempt 2).
- **`ook`: no message that ends in a 0.** sigrok adds a 1 to those that was never sent. The session has a reason from the specification, and says itself
  that it read that page closely only after attempt 1.
- **`st7735`: 16 of the display's 54 commands.** 33 were left out because they read from the display or are for the factory. Five are legal: sigrok crashed
  on one (35h), and the others (26h, 34h, 38h, 39h) were not tried, because the same was likely. Attempts 1 to 4 all ended at the same line of the decoder,
  each at another command that it does not know. The program is the same in all five. This protocol is also close to what the chip spoke before: it is SPI
  with one more wire. The repository has Raspberry Pi's program for a similar display, and the session did not open it.

### The expected text got another content: 10 protocols

The values always came from the random data. But no document says how sigrok writes them, and on which bits, and a failed attempt shows it. After that, the
judge's second set of data had to come out right, too.

- Other lines, or in another order: `ir_rc6` (sigrok reports the beginning of 5 of the 20 frames twice), `swim`, `flexray`, `sda2506`, `mdio`, `avr_pdi`,
  `seven_segment`.
- Other words: `ir_rc5` (seven names of devices and keys are copied from what sigrok had printed; the numbers were right), `t55xx`, `spdif`.

In eight of these ten the last failed attempt and the PASS have the same recording, byte for byte: the chip had been right. The hashes are in
`attempts.jsonl`. In `sda2506` the wait for the memory got 0.4 ms longer. `flexray` sent other frames, because the test had set a number of the network
wrong.

In two more only small and capital letters in hex numbers were wrong: `ac97` and `usb_power_delivery`. They stay in every count. The chip's wires in `ac97`
are the same in both attempts.

### The host loads a second program: `swd`

The chip holds 32 instructions at a time, and this protocol takes 49. First a debugger has to wake the port up: 50 or more high bits, 16 bits that switch
it from JTAG to SWD, and 50 or more high bits again. That program has 17 instructions. When it is done, the host stops its lane, writes the 31 instructions
for the transfers over it, and starts the lane again, all while the pins are recorded. The clock is one instruction on another lane, and it never stops.
Only one of its periods is longer, 84 clock cycles of the chip and not 80, where the host starts both lanes in step again. So besides the messages the host
wrote 736 bits: the 31 instructions, and the registers that set up, stop and start the lanes.

By rule 5 this is a plain PASS: the host changes the program, and it does not encode anything for the chip. But [the rules](../README.md#the-rules) don't
say if a host may load a program while the pins are recorded, and the session asks that in its notes. If you think that it may not, take `swd` out of all
three counts.

Some of what is legal was not sent here either, but not because of sigrok. The session chose that before its only attempt, and did not try if sigrok reads
it. Reserved bits are always 0, and so are three fields that would change the messages after them: ORUNDETECT, TRNMODE and DPBANKSEL. With ORUNDETECT the
port wants data after WAIT and FAULT too, and the program can't send that.

### Speed

Most of them run at the speed of the real thing.

- **Three do not, the bold ones in the table.** `lpc` has a clock of 10 MHz, and on a mainboard it is 33. The chip can't make 33 from its own 40. `ac97`
  runs at a tenth of its 12.288 MHz: at full speed a bit would last three clock cycles of the chip, and the session found no program for that, on paper.
  There the chip also makes the clock, which the specification allows; usually the codec does. `z80` makes its transfers at full speed, but only four in a
  row. Then it stands still for up to 55 µs, because the host of the test is slow. The first Z80 did not allow that, later ones do.
- **Eleven are allowed to be faster**, those with an "up to" in the table. `can` ran at 1 Mbit/s on the Python model only, `microwire` at 1 MHz and
  `sdcard_sd` at 10 MHz without sigrok. 400 kHz is for an SD card that has no address yet. `swim` has a faster format, and the program does not send it.
  The rest was not tried faster.
- `tdm_audio` has no one standard. It sends 8,000 frames a second, and sound often has 48,000, because the host of the test is too slow for more. The
  specification of `swd` gives no highest clock, and [Arm's firmware for debug
  probes](https://github.com/ARM-software/CMSIS_5/blob/5.9.0/CMSIS/DAP/Firmware/Config/DAP_config.h#L85) starts at 1 MHz. Here it is 500 kHz, and the host
  of the test can't do much more: what is written must be in the chip 9 bits after a transfer begins, and by the notes that works at 625 kHz and not at
  714. `am230x` is asked again after 1 ms, and the data sheet wants 2 s.
- **A slow chip clock is for the simulation**, as with the eight. 16 have one. The wires are as fast as they should be, and at 40 MHz a divider changes and
  the program stays. Twelve of the 16 sessions tried that, with a few messages, and some only on the Python model. Five more have a clock that is a
  multiple of the bus's, such as 13.56 MHz for `miller`.
- **The eight, measured the same way:** `dali` (1,200 bit/s), `em4305` (125 kHz) and `usb_signalling` (1.5 Mbit/s) run at the speed of the standard, and
  `wiegand` at a usual one. The sessions chose 5 MHz for the clock of `jtag`, 20 MHz for that of `aud`, and 50,000 steps a second for `stepper_motor`. In
  `ieee488` each byte waits for the slowest listener.

### Knowledge from training

14 of the 36 sessions write that they remembered something about sigrok's decoder, or may have. `microwire`, `sdcard_sd` and `spdif` used it: which lines
the decoder gives, three rules for its texts, how it measures the bit rate. `ir_rc5` and `am230x` say that two guesses each may come from there. The others
are `can`, `dcf77`, `dmx512`, `i2s`, `lpc`, `mdio`, `ps2`, `seven_segment` and `t55xx`. `i2s` also knew that Raspberry Pi has published a PIO program for
I2S, with loops like the ones here. No session opened a decoder's source, or a PIO program for its protocol; a search through their logs found neither. But
when a decoder crashed, the judge printed the error with one line of its source: in `qi`, `lpc`, `sdcard_sd` and `st7735`.

### Where a recording begins and ends

That was chosen for sigrok in four. None of the counts above looks at it. In `em4100` it begins in the middle of the first bit, or sigrok is half a bit
off. The other 16 frames are whole. In `spdif` it begins right before the first edge, or sigrok says nothing at all. `dmx512` begins with a short rest of
the line, because a long one looks like a BREAK. In `usb_power_delivery` the wire moves once more after the last message, or sigrok does not report that
one. Count these against a protocol as well, and the strictest count is 14, not 16: `em4100` and `usb_power_delivery` fall out, and the other two are out
already.

## Why attempts failed

13 protocols passed at attempt 1. In the other 23 there are 37 attempts that failed:

| | Attempts | In |
|---|---|---|
| The expected text was not what sigrok writes | 14 | `ir_rc5` (2 times), `avr_pdi`, `ac97`, `flexray`, `ir_rc6`, `mdio`, `sda2506`, `seven_segment`, `spdif`, `swim`, `t55xx`, `usb_power_delivery`, `z80` |
| sigrok misread a legal signal | 8 | `dmx512` (2 times), `can`, `lpc`, `ook`, `ps2`, `qi`, `sdcard_sd` |
| sigrok's decoder crashed | 8 | `st7735` (4 times), `lpc` (2 times), `qi`, `sdcard_sd` |
| sigrok got the wrong wire, the wrong polarity, or a recording that began at the wrong moment | 6 | `t55xx` (3 times), `spdif` (2 times), `em4100` |
| The program was wrong: it stopped the clock with the last bit, and a receiver needs one more | 1 | `i2s` |

## Four sessions that broke off

`can` and `ac97` needed a second session, and `swd` a third. An answer of the model may have 128,000 tokens at most, and each time one answer was longer.
So the session ended, after 89 minutes in `can`, 127 in `ac97`, and 105 and 131 in `swd`. Each was before its first attempt, and its folder was still
empty. The next one began as the registered script does it after that: the same text, and the folder as it was left. For `swd` four text files with parts
of the specification also lay in the temporary folder. The third session writes that it saw their names and did not open them.

The third session of `swd` was paused for 7 hours and 38 minutes, because the computer had to be closed. The minutes in the table leave that out.

## What the documents should have said, again

Nothing was changed after the eight, so the same gaps cost time again. 30 of the 36 notes ask for more in [formats.txt](../formats.txt): small or capital
letters, which bits a text covers, or one whole message in order. 26 warn that `isa.execctrl(jmp_pin=...)` moves the end of the loop, 20 that some words
can't be labels, and six ask what to do when sigrok can't read a legal message. Three things are new. The judge should not print a line of the decoder's
source when it crashes. Every test needs a time limit, because a simulation that hangs is an attempt as well. And the rules should say if the host may load
a second program while the pins are recorded.
