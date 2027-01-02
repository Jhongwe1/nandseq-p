# PS/2: notes

**Verdict: PASS, on attempt 2 of 10, without host coding.** The chip plays a keyboard, and sigrok's `ps2` decoder reads
all 32 of its frames, with both sets of random data.

## The protocol

PS/2 joins a keyboard or a mouse to a PC with two wires, CLK and DATA. Resistors pull both high; each side can only
pull a wire low or let it go. **The message is one frame of 11 bits:** a start bit (0), a byte with its lowest bit first,
a parity bit that makes the number of ones odd, and a stop bit (1). The keyboard makes the clock, and the PC reads DATA
when CLK falls. After a byte the PC can hold CLK low until it has dealt with it. The first frame, 22h (not to scale):

```
CLK     --\_/-\_/-\_/-\_/-\_/-\_/-\_/-\_/-\_/-\_/-\_/-\_________/----
falls     1   2   3   4   5   6   7   8   9   10  11  12
DATA      0   0   1   0   0   0   1   0   0   1   1   the PC holds CLK low
        start  the byte, lowest bit first  parity stop
```

## What the chip does

NANDseq-P has four small processors ("lanes") that run Raspberry Pi PIO programs. A host loads the program and feeds it.

- **The host sends 8 bits per message, the byte, and computes nothing.** The chip makes the start, parity and stop bits,
  the clock and the gaps.
- **One lane, 23 of the 32 instructions** ([ps2.pio](ps2.pio)), **10 MHz clock**, divided by 50: a tick is 5 µs. My
  two tests also pass at 40 MHz, divided by 200 (16 frames, not judged). That takes four times as long to simulate.
- It sends only when both wires are free. If the PC cuts a frame off, it sends it again (the test `cut_off`).
- The bench plays the PC. It checks each frame, and its times against IBM's figure 6. Holding CLK low after each byte
  makes 64 of the 768 changes on CLK; the chip makes all the others.
- Not done: commands from the PC to the keyboard. The decoder does not read them either.

Not counted: [listen.pio](listen.pio) (one lane, 19 instructions) hears the recording and hands the host the same 32
bytes. It checks the parity itself: a copy with one bit inverted gives no byte, and sets a flag.

## What went wrong

- **Attempt 1 failed because of my bench:** its PC never held CLK low. The decoder ends the 11th bit at the next fall of
  CLK, and does not count that one. So it took my next start bit for it, and lost its place. In IBM's typical
  sequence the PC makes this fall (steps 5 and 7). `ps2.pio` is the same file in both attempts.
- My first `cut_off` passed a program that I had damaged on purpose. Now it catches all four damaged ones I tried.

## What the documents of this repository should have said

- **formats.txt:** what a decoder needs from the other device; `--show` does not tell about the 12th fall either. And
  which bits an annotation covers, because the order of expected.txt depends on it. I guessed, rightly, that `word`
  covers the eight data bits.
- **`load_frames` in host.py** ORs `execctrl` into the program's own wrap, and `isa.execctrl()` has `wrap_top=31` by
  default. Whoever sets only `jmp_pin` loses the `.wrap`, as `uart_rx` in test/test.py does (it works only because
  unused memory holds `JMP 0`). Pass `wrap_top=0`.
- **The assembler** takes `zero` and `one` for numbers, as pioasm does, so they can't be labels. Its error doesn't say so.

## What I opened outside this repository

- IBM, "Keyboard and Auxiliary Device Controller", October 1990, pages 7-16 (the protocol: 13-16):
  https://www.ardent-tool.com/docs/pdf/ibm_hitrc07.pdf, also without `www.`, and the copy that the tool saved
- The same chapter of May 1988, in the web reader's summary, and the two pages on the way to it:
  https://archive.org/stream/bitsavers_ibmpcps2PereInterfaceTechnicalReferenceMay88_20785559/Personal_System_2_Hardware_Interface_Technical_Reference_May88_djvu.txt,
  the same with `PS2_Hardware...`, and https://archive.org/details/bitsavers_ibmpcps2PereInterfaceTechnicalReferenceMay88_20785559
- A. Chapweske, "The PS/2 Mouse/Keyboard Protocol": https://www.burtonsys.com/ps2_chapweske.htm (the same)
- http://www.mcamafia.de/pdf/ibm_hitrc07.pdf did not open: its certificate is for another name
- Three web searches, `sigrok-cli --show -P ps2`, and this session's `env.sh` (the temporary folder)

No decoder source, no sigrok test, no PIO program for PS/2. After attempt 1 I half remembered from training that this
decoder skips bits that can't be a start bit; what I acted on is a table of the clock edges in my own recording.
