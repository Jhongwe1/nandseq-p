# RC-6 (sigrok's decoder `ir_rc6`)

**PASS at attempt 2 of 10, without host coding.** Attempt 1 failed because `expected.txt` did not yet know how
this decoder writes. The chip's program and the recording are the same, byte for byte, in both attempts.

**The protocol.** RC-6 is Philips's protocol for infrared remote controls. The remote sends light that flickers
at 36 kHz, and a receiver module turns it into a plain signal: 1 while there is light (a "mark"), 0 while there
is none (a "space"). That signal is what sigrok reads. Time is counted in t = 16 periods of the 36 kHz =
444 µs. A bit lasts 2t: a 1 is a mark and then a space, a 0 is a space and then a mark.

**The message** is one frame. The test sends 20: 8 in mode 0 and 12 in mode 6A, with 508 random bits in them.

| Part | Length | Value |
|---|---|---|
| leader | mark 6t, space 2t | always the same |
| start bit | 1 bit | always 1 |
| mode | 3 bits | from the payload: 0 or 6. I found no public description of the others |
| trailer | 1 bit of 4t instead of 2t | mode 0: the toggle bit, from the payload. Mode 6A: 0, which is what the A means |
| address | 8 bits, in mode 6A 16 | from the payload; in mode 6A the first bit is always 1 |
| command | 8 bits, in mode 6A 16 | from the payload |
| silence | space 6t | always the same |

**What the host sent.** For each frame the mode, trailer, address and command, as bytes. Four zeros fill up the
first byte, and the chip throws them away. That is 24 bits for a frame in mode 0, which lasts as long as 29 bits
on the wire, and 40 bits in mode 6A, which lasts 45. The host computed nothing; RC-6 has no checksum. All the
rest comes from the chip: it even finds out from the mode how many bits follow.

**On the chip.** Two of the four lanes (small processors) and 30 of the 32 instructions. `rc6_tx` (27) makes the
frames on pin 8, which sigrok reads. `rc6_carrier` (3) sends the same frames on pin 9 as pulses at 36 kHz, for
an infrared LED. The clock is 324 kHz, with dividers 36 and 3, so that the simulation is short. At 40 MHz they
are 4440 and 370; I tried those with one frame of each mode, on the repository's model only.
The judge doesn't see pin 9 and may accept loose timing, so the test checks both pins: every edge on pin 8 is in
the clock cycle that the specification asks for, and every t of light has 16 pulses of a third of a period.

**Judge this for yourself.** `expected.txt` follows two habits of the decoder that I only learned from
attempt 1. It is still computed from the payload, and the judge's second set of data confirmed both.
- The decoder calls the leader a bit as well: `bit 1`.
- If the trailer equals the first bit of the address, the light changes just between the two, and the decoder
  says leader, start bit, mode and trailer twice, with the same sample numbers. The chip sent them once. This
  concerns 5 of the 20 frames and 20 of the 772 lines.

**Listening** (not counted) works too. `rc6_rx`, one lane and 29 instructions, hears the recorded wire and gives
the host the same 84 bytes; with the judge's second set of data it works as well. If one bit of the recording is
inverted, it hears the other value, and if it starts in the middle of a frame, it waits for the next one. On the
model it still hears every byte with a clock that is 11 % too fast or too slow.

**What went wrong, and what the documents should have said**
- `heldout/formats.txt` has one example of each text. One whole message in the judge's order would have shown
  the two habits, and that numbers have at least two digits, not four (`Data: AD3`). The rules should also say
  what to do when a decoder repeats itself.
- "More than one FIFO bit per wire and bit time" is a fail, but do unused bits count? `host.json` counts them: one
  32-bit word for a frame in mode 0 would be 32 bits in 29 bit times. So I push bytes.
- `h.load(execctrl=isa.execctrl(jmp_pin=...))` sets the program's wrap to 31, the default of `wrap_top`. Pass
  `wrap_top=0`. The `listen` example doesn't, and works only because empty memory is `jmp 0`.
- The simulation runs about 20,000 clock cycles a second here, so a slow protocol needs a slow clock.

**Opened outside this repository.** The shell has no network; a page reader (an AI agent) quoted the pages to me.
- [SB-Projects](https://www.sbprojects.net/knowledge/ir/rc6.php): mode 0, all its times. My main source.
- [IRMP](https://www.mikrocontroller.net/articles/IRMP_-_english), table "RC6 + RC6A", and
  [IRremote](https://arduino-irremote.github.io/Arduino-IRremote/ir__RC5__RC6_8hpp_source.html): mode 6A and its first bit.
- hifi-remote.com, frames as formulas: [RC6](https://hifi-remote.com/wiki/index.php/RC6),
  [RC6-?-??](https://hifi-remote.com/wiki/index.php/RC6-%3F-%3F%3F), [MCE](https://hifi-remote.com/wiki/index.php/MCE),
  [RC6-6-20](https://hifi-remote.com/wiki/index.php/RC6-6-20).
- Linux: [the protocol list](https://docs.kernel.org/userspace-api/media/rc/rc-protos.html) and
  [ir-rc6-decoder.c](https://codebrowser.dev/linux/linux/drivers/media/rc/ir-rc6-decoder.c.html): mode 6 with trailer 0 is 6A.
- [PCB Heaven](https://www.pcbheaven.com/userpages/The_Philips_RC6_Protocol/) refused the reader (403). Seven web searches.
- On this machine: `sigrok-cli --version` and `--show -P ir_rc6`, and `env.sh`, which names the session's temporary folder.

I found no text by Philips itself. I opened no source of the decoder, no sigrok test and no PIO program for RC-6.
