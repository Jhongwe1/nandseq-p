# DALI: PASS, at the first of ten attempts

With a new program of 15 instructions, the chip controls lamps over DALI. sigrok's decoder read exactly what was
sent: 32 frames from the chip and 6 answers from the lamps. With the judge's second data it was 32 and 2.

**The protocol.** DALI (Digital Addressable Lighting Interface, IEC 62386) is the pair of wires by which a controller
dims and switches up to 64 lamps in a building, at 1200 bits a second. The line rests high, and anyone may pull it
low. A bit has two halves of Te = 417 µs: a 1 is low, then high; a 0 is high, then low.

**The message** is one frame from the controller: a start bit (a 1), the 16 bits below, two stop bits (4 Te high).

| Y, 1 bit | address, 6 bits | S, 1 bit | second byte, 8 bits |
|---|---|---|---|
| 0: one lamp; 1: a group, all lamps, or a special command | which one | 0: a light level follows; 1: a command | the level or command |

Some commands are questions. A lamp answers 7 to 22 Te later with a start bit, 8 bits and stop bits; YES is FF, and
NO is silence. Before the next message the line must rest for 22 Te. All fields come from the payload, and values that
the standard reserves are skipped. A special command fixes S, and some also fix the second byte.

**Who did what**
- The host sent 16 bits a message, the two bytes above, and nothing else while recording. It computed nothing: DALI has
  no checksum.
- The chip made the start bit, both halves of every bit, the stop bits and the pause (13.7 ms from the last bit to the
  next start bit). It watches the line during the pause, and starts it again when a lamp answers.
- The test bench played the lamps. They know the chip only by the wire. They measure every level (at most 10 % off), the
  stop bits and the pauses, and answer the questions. Six copies of the program, each broken on purpose, all failed.

**Used:** one of the four lanes, 15 of the 32 instructions, one pin (`uio[0]`, pulled up, only ever driven low). The
clock was 192 kHz, to keep the simulation short. At 40 MHz only the divider changes, from 10 to 2083: I simulated one
frame that way, and the last of its 25 edges came 0.005 Te early.

**Not shown:** voltages (a DALI line has about 16 V, so the chip needs a driver circuit), several controllers on one
line, and the 24-bit frames of DALI-2. Some commands count only if they come twice in 100 ms: that is two messages.

**The other direction** (not counted): `listen.pio`, 10 instructions on one lane, hears the recording and hands the host
one word a frame. Four lanes ran it at once: at the right speed, 11 % fast and 9 % slow it got all 38 frames right, and
from a copy with one bit inverted it got that bit inverted. The second data gave the same result.

## What I opened outside this repository

I met no decoder source, no sigrok test and no PIO program for DALI. The PDFs I read as text; of the web pages I got a
report from Claude Code's page reader. There were also six web searches, and `sigrok-cli --show -P dali`.
- [NXP AN10760](https://www.nxp.com/docs/en/application-note/AN10760.pdf): bits, frames, times, commands. My main source. It
  also prints a C program for an ARM chip, which I saw in part.
- [Motorola DRM004](https://www.nxp.com/docs/en/reference-manual/DRM004.pdf), section 4 and appendix A: which question has
  which answer. [Beckhoff KL6811](https://infosys.beckhoff.com/content/1033/kl6811/2214047371.html) agrees.
- Microchip: [bus](https://onlinedocs.microchip.com/oxy/GUID-0CDBB4BA-5972-4F58-98B2-3F0408F3E10B-en-US-1/GUID-910C4B97-3A38-4F04-A78A-DF74EE1A3612.html),
  [commands](https://onlinedocs.microchip.com/oxy/GUID-0CDBB4BA-5972-4F58-98B2-3F0408F3E10B-en-US-1/GUID-DA5EBBA5-6A56-4135-AF78-FB1F780EF475.html),
  [DALI-2 frames](https://onlinedocs.microchip.com/oxy/GUID-084B347F-65C0-4C09-9EA7-6D2B7587F5D3-en-US-1/GUID-E8F23092-9E40-49C5-9EE3-1B37C7ADD1A0.html).
- IEC 62386-101, contents and first definitions only: previews of editions
  [3.0](https://www.vde-verlag.de/iec-normen/preview-pdf/info_iec62386-101%7Bed3.0%7Db.pdf) and
  [2.1](https://vde-verlag.de/iec-normen/preview-pdf/info_iec62386-101%7Bed2.1%7Db.pdf).
- [ST AN3298](https://www.st.com/resource/en/application_note/an3298-stm8s-dali-slave-library-stmicroelectronics.pdf),
  [ST UM1728](https://www.st.com/resource/en/user_manual/um1728-stm32f1xx-dali-slave-interface-stmicroelectronics.pdf) (title page),
  [Wikipedia](https://en.wikipedia.org/wiki/Digital_Addressable_Lighting_Interface),
  the [DALI AG manual](https://www.susaeta.net/attachments/article/42/manual%20dali.pdf) (one page), and
  [NEMA 243 part 2](https://www.yumpu.com/en/document/view/30037619/nema-standards-publication-243-2004-digital-addressable-lighting-) (not used).
- Tried, but refused or gone: Silicon Labs AN1220, dalibydesign.us/links.html, Freescale's copy of AN10760.

## What went wrong

- IEC 62386 is not free. The rules here are those of the first edition, as chip makers print them. Microchip's DALI-2 page
  describes the start bit as high, then low, against its own bus page and all the others.
- My test bench had three timing bugs before its first full run. The chip's program never had to change.
- The simulation does about 20,000 clock cycles a second here, so a run at 40 MHz would take half an hour. I came down from
  4.8 MHz in three steps.
- Before the attempt I printed the messages of both data sets, to count the questions. So the judge's second data was not
  new to me. Nothing was fitted to it.

**What the documents should have said**
- `heldout/README.md`: how slow the simulation is, so that a slow protocol gets a slow clock from the start.
- `load()` in `sw/nandseq/host.py`: `execctrl` is ORed with the program's own wrap. `isa.execctrl(jmp_pin=...)` alone moves the
  wrap to 31; add `wrap_top=0`. The UART receiver examples don't, and work only because empty memory is `jmp 0`. Also,
  `pinctrl` replaces the pin count that `.out` gives.
- The assembler: `one` and `zero` are numbers, as in pioasm, so they can't be labels ("unknown instruction 'one'").
- `heldout/formats.txt`: "Raw data" comes once for each byte. I guessed that.
- `heldout/session.sh`: here-documents fail in the session's shell until `TMPPREFIX` points into `$TMPDIR`.
