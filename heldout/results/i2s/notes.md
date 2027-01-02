# I2S: PASS, attempt 2 of 10

One lane and 16 instructions send it. The host sends the words and nothing else: a pass without host coding.

**The protocol.** I2S carries digital sound from chip to chip, say from a processor to the converter behind a
loudspeaker. SCK is the clock, one pulse a bit; the receiver reads the other two wires when SCK rises. SD carries
the words, each one sample of sound: a signed number, most significant bit first. Left and right words take turns,
and WS says whose word it is: 0 left, 1 right. A word begins one clock after WS changes, so its last bit goes out
when WS already shows the next channel:

    SCK  __--__--__--__-- .. __--__--__--     - is 1, _ is 0
    WS   ----____________ .. ____--------
    SD    1   0   31  30  ..  1   0   31      the bits, by number
         right  |left word          |right

**The message** is one word. The specification leaves its value open, and the word length to the system. I took
32 bits, so that all eight hex digits that the decoder prints come from the random data. The test sends 64 words in
one stream, 2048 random bits.

**The host** sent 32 bits for each word, the word itself, and computed nothing. SCK, WS, the order of the channels
and the start come from the program.

**The chip** runs small programs on four lanes, in the instruction set of Raspberry Pi's PIO. `i2s.pio` takes one
lane and 16 of the 32 instruction words. At 40 MHz, divided by 8 for the lane, an instruction takes 200 ns and a bit
takes two: SCK falls and SD changes, then SCK rises. That is 2.5 MHz, the rate of the specification's own example,
and the test checks the wires against that example's limits. When the host has no next pair of words, SCK goes on and
the left channel gets zeros; a second test shows that the channels stay in step. If only the right word of a pair is
late, SCK waits for it.

**What went wrong**

- Attempt 1 heard 63 of the 64 words. My first program stopped SCK on the last bit of the last word. But a receiver
  takes a word over with the clock after it (Figure 6 of the specification), and the specification calls the clock
  continuous. I had read both and thought that a stop at the end does no harm. My test did not notice, because its
  receiver took each word over one clock too early. Now SCK goes on, and the receiver in the test works like
  Figure 6: with the first program, that test fails.
- `left` and `right` are words of the assembler and can't be labels. It only said `unknown instruction 'left'`.

**What the documents of this repository should have said**

- `load_frames()` in `host.py` ignores a program's `.clock_div` and, if the caller gives a `pinctrl`, the pin counts
  of `.out` and `.set`.
- `isa.execctrl(jmp_pin=...)` also sets WRAP_TOP to 31, which `load_frames()` ORs into the program's own `.wrap`: add
  `wrap_top=0`. `uart_rx` runs without it only because it wraps to address 0 and empty instruction memory is `jmp 0`.
- Which words can't be labels; and in `harness.py`, that a decoder may report a message only when the wires move on.

**The other direction** (not counted). `listen.pio`, one lane and 15 instructions, hears the recorded wires on input
pins and hands the host the same 64 words, at half the speed because the host in the test reads one word at a time.
From a copy with one bit inverted it hears just that bit inverted. Started inside a left word, it skips to the next one.

**What I opened outside this repository**

- NXP UM11732, *I2S bus specification*, 2022, pages 1 to 11 of 14: <https://www.nxp.com/docs/en/user-manual/UM11732.pdf>
- Philips, the same text in its edition of 1996: <https://www.fdi.ucm.es/profesor/mendias/PSyD/docs/I2SBUS.pdf>
- The results of two web searches for these, and the decoder's help text (`sigrok-cli --show -P i2s`).

I did not open the decoder's source, sigrok's tests, other results or an I2S program for PIO. But from training I know
that Raspberry Pi has published one (`audio_i2s` in pico-extras), with bit loops like the ones here. I also half
remembered the decoder's source, and wrongly: I expected it to report a word with its last bit.
