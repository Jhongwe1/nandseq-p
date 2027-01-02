# PDI (`avr_pdi`): PASS at attempt 2 of 10

**The protocol.** Over PDI, a programmer loads and debugs an XMEGA, a microcontroller by Atmel (now Microchip).
PDI_CLK is the clock, always from the programmer. PDI_DATA carries bytes both ways, in turns, each as a frame of
12 bits: a 0, the 8 data bits with the lowest first, a parity bit and two 1s. Between frames the wire is high.

**The chip.** NANDseq-P has four lanes: small processors that move pins and share a memory of 32 instructions. A
host hands them data over SPI, through short queues (FIFOs).

**The test.** One lane is the programmer; the test bench plays the XMEGA. sigrok, software for logic analyzers,
reads the recorded wires and reports exactly what was sent and answered: 484 items, and 143 in the judge's second
run, with other data.

**The message** is one PDI instruction: a byte that says what to do, the numbers that belong to it and, if it
reads something, the device's answer. The first one writes 4 bytes at a 4-byte address: the host gives the lane
`4f aa cc e6 ab 12 ad 08 c3`, and sigrok reads `Insn: STS a4, i4`, `Data: 0xabe6ccaa`, `Data: 0xc308ad12`. The
test draws instructions until each of the eight has come up: 173 messages, 975 frames.

| Instruction | What it does | Messages | Bits from the host, each | Bytes answered, each |
|---|---|---|---|---|
| LD | read at the pointer, or read the pointer | 40 | 8 | 1–56 |
| LDS | read at an address | 37 | 16–40 | 1–4 |
| STS | write at an address | 37 | 24–72 | – |
| ST | write at the pointer, or set the pointer | 35 | 16–488 | – |
| REPEAT | run the next instruction several times | 11 | 16–40 | – |
| LDCS | read a register of PDI itself | 8 | 8 | 1 |
| STCS | write one | 4 | 16 | – |
| KEY | unlock the memories for programming | 1 | 72 | – |

**The host** sent 8 bits for each byte, 5176 in all, and computed nothing for them: no host coding. The lane makes
the clock, the sequence that switches PDI on, and the start, parity, stop and idle bits; to listen, it lets go of
PDI_DATA. The host must wait for an answer before it hands over the next instruction, because the lane can't tell
which bytes are instructions. It also checks the answer's parity and stop bits, which the lane only passes on.

**Used:** 1 lane, 30 of the 32 instructions, a 40 MHz clock divided by 2. A bit takes 8 ticks: PDI_CLK has 2.5 MHz.

## Where the manual leaves a choice

- The instruction byte is one field; the 189 values that are no instruction are skipped. Reserved register bits
  are 0. KEY carries the one key that the manual gives.
- REPEAT's count sets how long the next message is, up to 16 GiB, so I keep only its lowest 4 bits. Only LD or ST
  follows it: the manual doesn't say if a repeated LDS or STS gets its address again.
- Numbers go lowest byte first (manual, 29.6.2). One example in Atmel's note AVR1612 has the highest first.

**Not shown:** BREAK, 12 low bits that end an error state (this program can't send it); switching PDI off; a real
XMEGA. How PDI is switched on, the idle bits and the clock's lowest speed are checked only by my model of the XMEGA.
If the host reads an answer too slowly, the lane stops the clock: for 25 µs at most here; the device allows about 100.

## What went wrong, and what the documents should have said

1. **Attempt 1 failed on my list, not on the signal**; program and recording were the same as in attempt 2. sigrok
   gives one item for each number, not for each byte. formats.txt shows only `Data: 0x03`; it should say that, and
   that the highest byte comes first. I learned it from attempt 1's output; the values come from the payload.
2. `one` and `next` can't be labels: "unknown instruction 'one'". isa.md should list the reserved words.
3. `isa.execctrl()` sets `wrap_top=31` by default, and `load_frames` in host.py ORs that into the program's own
   `.wrap`, which is then lost. I saw it in time. The library should say: pass `wrap_top=0`.
4. The listener's first run failed: the damaged recording ends inside a frame, and the lane finished that frame
   with the start of the next recording. The test now restarts the lane in between.

**The other direction** (not counted). `listen.pio`, 1 lane and 8 instructions, heard the recording at a quarter of
its speed, because the host reads slowly. The host got all 975 frames and cut them into the same 173 messages. In a
copy with one bit inverted it found the wrong parity.

## What I opened outside this repository

- [XMEGA A manual](https://ww1.microchip.com/downloads/en/DeviceDoc/doc8077.pdf), 8077I, chapter 29: the specification
- [AVR1612](https://ww1.microchip.com/downloads/en/AppNotes/doc8282.pdf), 8282A: Atmel's note on a PDI programmer
- [ATxmega128A1 datasheet](https://ww1.microchip.com/downloads/en/DeviceDoc/Atmel-8067-8-and-16-bit-AVR-Microcontrollers-ATxmega64A1-ATxmega128A1_Datasheet.pdf),
  8067O: the reset pulse (90 ns) and PDI's highest clock
- three web searches; I opened no other result, but took a longer reset pulse (1000 ns, ATxmega128A1U) from a summary
- `sigrok-cli --show` and `--version`, the session's `env.sh`, and the session's own log, to make this list

I met no source of the decoder, none of sigrok's tests and no PIO program for PDI.
