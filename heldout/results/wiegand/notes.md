# Wiegand

**PASS at the first attempt**, the only one made, without host coding. The listener, which is not counted, works too.

## The protocol

Hold a card to the reader beside a door, and the reader sends the card's number to the door's controller, the
"panel", over two wires: DATA0 and DATA1. Resistors in the panel keep both high. For a 0 the reader pulls DATA0 low
for a moment, for a 1 it pulls DATA1 low. There is no clock and no end mark: a long silence ends a message.

The message is one card number in the standard 26-bit format. 16 were sent, with 384 random bits.

| Bits, in the order sent | What | From |
|---|---|---|
| 1 | even parity over bits 2-13 | computed by the host |
| 2-9 | facility code, highest bit first | payload, 1 byte |
| 10-25 | card number, highest bit first | payload, 2 bytes |
| 26 | odd parity over bits 14-25 | computed by the host |

| Time on the wires | Sent | Limits of the standard |
|---|---|---|
| a pulse | 50 µs | 20-100 µs |
| from one pulse to the next | 2 ms | 0.2-20 ms |
| silence between messages | 53.2 ms | none found; it must be longer than 20 ms |

The judge does not look at these times, so `test_wiegand.py` checks them. sigrok ran with its default options.

## The chip

NANDseq-P has four small processors, called lanes, that run programs on its pins with exact timing. A host, for
example a microcontroller, loads a program and then puts 32-bit words into a lane's queue.

- **The host sends 32 bits per message:** the message's 26, and 6 zeros that the chip drops, because a word has 32.
  It computes the two parity bits and nothing else.
- **The chip does the rest** with one lane and 12 instructions (`wiegand.pio`): the wire for each bit, the pulses, the
  distance between them and the silence.
- **Clock: 200 kHz**, divided by 5 for the lane. At 40 MHz the divider is 1000 and the program is the same.
- **Pins: `uio[0]` and `uio[1]`.** The chip only pulls them low or lets go. Panels usually pull up to 5 V and the chip
  has 3.3 V pins, so real wires need a level shifter.

**Listening** (`listen.pio`): one lane, 14 instructions. The host gets one word per message, with a 1 in front of the
first bit to show where it begins. A silence of 25 ms, set once by the host, ends a message. It heard all 16 messages
in the recording, and in a damaged copy exactly the damage. At 200 kHz it looks at the wires every 20 µs, as long as
the shortest pulse that the standard allows, so a real panel should run it at 1 MHz or more.

## What went wrong, and what the documents should have said

- The first simulation, with a 1 MHz clock, took 94 s. README.md allows a slower clock but should say why to take one:
  this machine simulates 18,000 clock cycles per second, and the judge simulates twice.
- A label named `zero` gave "unknown instruction 'zero'": in PIO assembly `zero` and `one` are numbers. No document
  here lists the reserved words.
- `isa.execctrl(jmp_pin=...)` also sets WRAP_TOP to 31, and `load_frames` ORs that into the program's own wrap: the lane
  runs past the program's end. `load_frames` should say that it needs `wrap_top=0, wrap_bottom=0`. I saw it in time;
  `listen` in test_controls.py has the mistake, and works only because empty memory reads `jmp 0`.
- docs/info.md should warn that `uo_out` pins are low from reset until a program sets them. Wires that rest high belong
  on `uio` pins with pull-ups.
- May the two numbers be 0? HID counts from 1, SimonsVoss and Keri from 0. The test skips zeros, but none came up.
- A comment in `wiegand.pio` says that the standard names no silence. That is more than I could check, because I could
  not read the standard. I left the file as it was judged.

## Sources

The standard, SIA AC-01-1996.10, is sold; its limits above are as Suprema quotes them.

- **Read:** [HID](https://www.idesco.com/files/articles/HID%20-%20Understanding%20card%20formats.pdf) (the format; this PDF is the only file outside the repository that I opened, besides my own logs),
  [SimonsVoss](https://help.simons-voss.com/system3060/srel3/en-GB/1447490315.html) (the bits),
  [Suprema](https://support.supremainc.com/support/solutions/articles/24000028006--biostar-2-configuring-pulse-width-and-interval-for-wiegand-input) (the times),
  Tibbo [1](https://docs.tibbo.com/object_ser_mode_wiegand) and [2](https://docs.tibbo.com/object_ser_interchardelay) (the end of a message),
  [Baltech](https://docs.baltech.de/developers/wiegand.html),
  [Wikipedia](https://en.wikipedia.org/wiki/Wiegand_interface),
  [Telaeris](https://telaeris.com/which-wiegand-do-you-mean),
  [Keri](https://www.kerisys.com/2017/07/27/what-wiegand-brief-history/).
- **Tried, but refused, empty or unreadable:** [SIA](https://www.securityindustry.org/industry-standards/sia-ac-01-1996-10),
  [ANSI](https://webstore.ansi.org/standards/sia/siaac01199610),
  HID [1](https://wcm-cce.cldnet.analog.com/media/en/technical-documentation/tech-articles/hid-understanding_card_data_formats-wp-en.pdf) and [2](https://www.hidglobal.com/sites/default/files/hid-understanding_card_data_formats-wp-en.pdf),
  Parallax [1](https://forums.parallax.com/discussion/download/96736/wiegand-protocol-format-pr25.pdf) and [2](https://forums.parallax.com/uploads/attachments/48887/74469.pdf),
  [ManualsLib](https://www.manualslib.com/manual/2457746/Aei-Dk-2822.html?page=50),
  [Allegion](https://kc.allegion.com/kb/article/how-to-understand-wiegand-format-on-handreader),
  [Global Sources](https://p.globalsources.com/IMAGES/PDT/SPEC/576/K1148072576.pdf),
  [Tibbo](https://docs.tibbo.com/object_ser_wiegand).
- **Ten web searches.** I met no decoder source, no sigrok test and no PIO program for Wiegand.
