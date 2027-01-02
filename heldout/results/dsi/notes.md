# DSI: PASS at the first of ten attempts

**The protocol.** DSI (Digital Serial Interface, Tridonic, 1991) is a lighting bus. A control unit tells every lamp
driver on its two wires how bright to be, and no driver answers a frame. NANDseq-P plays the control unit. It is a
chip that runs small programs with exact timing, each on one of four *lanes*; a host loads them and feeds them data.

**The message** is one frame with one byte in it, the dimming value: 0 is off, 255 is full. The line is low when
idle. A frame is 21 half-bits of 833.3 µs. A data bit 1 is high, then low; a 0 is low, then high (Manchester code).
The first one sent:

    start   D7 D6 D5 D4 D3 D2 D1 D0   stop   pause
      1     10 01 01 01 01 01 10 01   0000   low for 5 ms or more     (value 82, hexadecimal)

**Who did what.** For each of 32 frames the host sent 8 bits, the dimming value, and computed nothing. The chip made
the start bit, the code, the stop bits and the pause (6.04 ms). It used one lane, 9 instructions of 32, and a clock of
120 kHz, divided by 25: 4 ticks per half-bit. The clock is slow only to keep the simulation short. With
`CLOCK_HZ = 40_000_000` in `test_dsi.py` the divider is 8333; one frame simulated that way passed the test's own
check. The judge has not seen it.

**That check** is a receiver written from the specification, stricter than a decoder: every edge is on the 833.3 µs
grid to the clock cycle. The bus voltages (10 to 15 V for a high) need a driver circuit outside the chip.

**The other direction** (not counted). `listen.pio`, one lane and 21 instructions, hears the recorded wire and hands
the host the same 32 bytes, also with bit times 10 % shorter or longer, the most that the specification allows. From
a damaged copy of ten frames it dropped the four broken ones and no other. It needs the chip's `WAIT` timeout.

**Inferred, not read.** The decoder writes `Startbit: 0`, but the specification calls the start bit a logical 1. A frame
begins with a rising edge, and in this code a rising edge is a 0. Capital hex digits were a guess, from `dali`.

## What went wrong, and what the documents should have said

- **Speed.** My first run, at 1.2 MHz, took 45 s; 32 frames at 40 MHz would take over 20 minutes. `heldout/README.md`
  should say that the simulation does about 20,000 cycles a second, and that 100 cycles per bit time are enough.
- **When is everything sent?** I waited for the lane's STALLED bit alone. At 40 MHz it was still set from before my
  write, and the recording stopped too early. `docs/isa.md` 10.1 should say that STALLED changes only on a lane tick:
  wait for an empty FIFO (FLEVEL) first, then for STALLED.
- **Wrap.** `isa.execctrl()` sets WRAP_TOP to 31 by default, and `load_frames()` ORs that over the program's own wrap.
  Neither says so. I passed `wrap_top=0`. The example `listen` does not: its `uart_rx` wraps at 31 instead of 8, and
  works only because empty memory reads as `jmp 0`.
- **`formats.txt`** should say which digits never change, and whether hex digits are capitals.
- My own slips: `one` is a keyword of the assembler, not a label; and my first receiver lost a frame that came right
  after a glitch, which the test now checks.

## What I opened outside this repository

- The specification: Tridonic, "DSI", version 2.0, 20.07.2001, in German, all 9 pages, read from the copy that the web
  reader saved: <https://www.mikrocontroller.net/attachment/19515/DSI_Spezifikation_V20_d_.pdf>
- <https://en.wikipedia.org/wiki/Digital_Serial_Interface>, which says the same in one sentence.
- Two web searches, with sigrok.org, github.com, gitlab.com and sourceforge.net blocked. I read only their summaries.
  Two sources in them contradict Tridonic, and I followed Tridonic: US patent 6188181 (start bit low) and Grokipedia
  (two stop bits).
- `sigrok-cli --show -P dsi`, `sigrok-cli --version`, and the session's `env.sh`, which sets the temporary folder.

I met no decoder source, none of sigrok's tests, no other session's work and no PIO program for DSI.
