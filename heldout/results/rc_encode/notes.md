# rc_encode: the PT2262 remote control encoder

**PASS, at attempt 1 of 10. No host coding.** The listener works too.

## The protocol

The PT2262 (or an equivalent, HX2262 or SC5262) is the chip in many key fobs and remotes for garage doors and radio
sockets. Twelve of its pins are each tied low ("0"), tied high ("1") or left open ("f", floating): the remote's code.
To send, it puts the twelve states on one wire, which switches a radio transmitter on and off. Nothing answers. Time
is counted in periods of its oscillator, α:

```
"0"    ████____________████____________        one character is 1 α
"1"    ████████████____████████████____
"f"    ████____________████████████____
sync   ████____________________________ ...    4 α high, then 124 α low
```

Twelve states and a sync bit are a *code word*. The least that a PT2262 ever sends is a *code frame*: the same code
word four times, without a gap. So the message here is a code frame.

## What the chip does

NANDseq-P has four small processors, called lanes, that run short programs and change pins at exact times. A host
loads the program and puts data words in a queue, the FIFO. One lane runs `rc_encode.pio`; one tick of it is 1 α.

| | |
|---|---|
| The host sends, for each message | one FIFO word of 32 bits: the 12 states, 2 bits each (0, 1, 2 = "f"), and 8 unused bits. It packs them and computes nothing; the protocol has no checksum |
| The chip adds | the two pulses of each state, the sync bit, the four copies, the low line between messages |
| Used | 1 lane, 20 of 32 instructions, 1 pin (`uo_out[0]`) |
| Clock | 100 kHz, divider 10: α is 100 µs, as with the suggested 3.3 MΩ resistor. At 40 MHz the divider would be 4000 and the wire the same; the slow clock only makes the simulation short |
| Recorded | 16 messages, all 192 states random (about 304 bits); 832 bits decoded. The host fed 512 bits, half a bit for each bit time of 32 α, and wrote nothing else |

`test_rc_encode.py` also compares all 3,200 edges on the wire with the datasheet, to the clock cycle. Not tried: the
infrared version (the same pulses on a 38 kHz carrier), other speeds in the judge, a real receiver.

**The other direction** (not counted): `listen.pio` (1 lane, 26 instructions) hears the recorded wire and hands the host
the same 16 FIFO words, each when its code word has come four times in a row. With one pulse changed, it leaves out
that frame and hears the next. On the Python model its tick may be 0.4 to 0.7 α instead of 0.5; at 0.3 and 0.8 it fails.

## Opened outside this repository

- **The specification used:** Princeton Technology's datasheet V3.8, pages 4 to 6: <https://radiolux.com.ua/files/pdf/PT2262.pdf>
- V4.0, a copy without pages 7 to 13: <https://www.mantech.co.za/datasheets/products/pt2262_s.pdf>
- Silan's SC5262, without the drawing of "0", "1" and "f": <https://www.maltepoeggel.de/data/usbfunk/sc5262.pdf>
- Fetched but not read: <https://www.janbeeprojects.nl/433MHZ_systeem/datasheets/SC5262-Xmitter.pdf>. Gave no PDF:
  <https://datasheet.lcsc.com/lcsc/1809291408_PTC-Princeton-Tech-PT2262-S_C42793.pdf>, now <https://www.lcsc.com/datasheet/C42793.pdf>
- Two web searches, without sigrok.org and github.com; this session's `env.sh`; `sigrok-cli --show` and `--version`

Claude Code's page reader, a helper agent, fetched the pages; I read the saved PDFs myself. I met no decoder source, no
sigrok test and no PIO program for this protocol.

## What went wrong, and what the documents should have said

- **Datasheets.** The shell has no network, and the page reader can't read a PDF but saves it, to be opened afterwards. The
  third copy was the first complete one. `prompt.md` should say how to read a PDF.
- **Simulation time.** The first run, with a 1 MHz clock, took 3 min 40 s: about 15,000 clock cycles a second.
  `harness.py` should give that number, so that a test can choose its clock by it.
- **Labels.** `next` and `one` are reserved words. The label `one:` is an error, but `jmp pin one` alone quietly means
  `jmp pin 1`. `docs/isa.md` should list the reserved words.
- **Wrap.** `isa.execctrl(jmp_pin=...)` also sets `wrap_top` to 31, and `load_frames` ORs that over the program's own. I saw
  it in time and passed `wrap_top=0`. The control `listen` doesn't, and works because empty memory is `JMP 0`.
- **Files outside.** The judge leaves `heldout/__pycache__` behind. I removed it.
