# TDM audio: PASS, attempt 1 of 10

**The protocol.** TDM (time-division multiplexing) carries several audio channels between the chips of one
board over three wires. A *frame* is one sample of every channel, one after the other, most significant bit
first; the next frame follows with no gap. BCLK ticks once for each bit, FSYNC marks where a frame begins, DATA
carries the bits. The sender changes the wires as BCLK falls, and the receiver reads them as it rises:

```
BCLK    ___‾‾‾___‾‾‾___‾‾‾___‾‾‾  ...  ___‾‾‾___‾‾‾___‾‾‾
FSYNC   ______‾‾‾‾‾‾____________  ...  ______‾‾‾‾‾‾______
DATA    ____________|b15  |b14    ...  |b1   |b0   |b15
                    channel 1          channel 8   channel 1 of the next frame
```

**The chip.** Four small processors, called lanes, drive its pins. One of them runs `tdm_tx`. Every instruction
also sets BCLK and FSYNC, so clock, frame sync and data come from one program and can't drift apart. The host
only keeps a queue filled with samples. If it is late, BCLK waits, so no bit is lost or invented.

| | |
|---|---|
| Verdict | **PASS** at the first attempt: 128 of 128 samples, with both sets of data |
| Message | a frame: 8 samples of 16 bits. 16 frames, 2048 random bits. There is no other field and no checksum |
| From the host | 128 bits a frame: the samples, two to a 32-bit word. It computes nothing: no host coding |
| On the chip | 1 lane, 12 instructions, clock 24.576 MHz, 24 cycles a bit: BCLK 1.024 MHz, 8000 frames a second |
| The test also checks | what sigrok does not: BCLK is steady, with equal halves; DATA and FSYNC change only as it falls |

**What the specification leaves open.** I found no single standard: chip makers define TDM in their manuals, and
the two ends must agree. 8 channels, 16 bits and the rising edge are sigrok's defaults. FSYNC may come 0, 1 or 2
bits before the first bit, and sigrok's help does not say which it reads. I took 1, as in the only TDM format of
the CS42448 (whose slots are 32 bits), and it was right. TI's McASP can be set to exactly the format above.

**Why 8 kHz.** The bench's host feeds at most one bit in 12 to 14 clock cycles, and TDM allows no gap. The
program could go faster: in a simulation that is not in this folder it sent the same frames at 48 kHz, with the
chip at 36.864 MHz, 6 cycles a bit, and the host's SPI twice as fast.

**Listening** (not counted): PASS. `tdm_rx` in `listen.pio` (1 lane, 17 instructions) hears the recording at half
speed and hands the host all 2048 bits. In damaged copies it reports an inverted bit as inverted, and after a
missing clock pulse it sets a flag and is right again two frames later.

**What went wrong, and what the documents should have said.** Both programs worked in their first simulation.
- `heldout/formats.txt` shows what a decoder writes, not which variant it reads: "FSYNC comes one bit before the
  first bit" was a guess. So was that small samples keep their leading zeros (`06cd`).
- Its `ch0: Channel 8` is no mistake: the decoder counts from 1, and the class is the number modulo 8.
- `heldout/README.md` should say how fast the bench's host feeds a lane, which limits a protocol without gaps.
- `load(execctrl=isa.execctrl(jmp_pin=...))`, as in the example `listen`, also moves the program's wrap to 31:
  `load` ORs the two, and `wrap_top` defaults to 31. It only works while the memory behind the program is empty.
  Passing `wrap_top=0` avoids it.
- `Program.symbol()` does not find a `.define` that stands before `.program`.
- `python3 -m nandseq.asm` leaves `sw/nandseq/__pycache__`, outside this folder. I deleted it.

**What I opened outside this repository.** I met no decoder source, sigrok test or PIO program for TDM.
- [TI SPRU041J](https://www.ti.com/lit/ug/spru041j/spru041j.pdf), McASP guide: sections 1.5, 1.6, 2.2.3, 3.2.2 and 3.6
- [Cirrus Logic CS42448](https://statics.cirrus.com/pubs/proDatasheet/CS42448_F5.pdf), data sheet: section 4.5.6
- [TI PCMD3180](https://www.ti.com/lit/ds/symlink/pcmd3180.pdf), data sheet: section 6.3.1.2; table 6-6 lists this rate
- [Linux audio interfaces](https://docs.kernel.org/sound/soc/dai.html): "mode A" is the 1-bit delay, "mode B" is 0
- No answer: Analog Devices MS-2275, as
  [PDF](https://www.analog.com/media/en/technical-documentation/tech-articles/MS-2275.pdf),
  [page](https://www.analog.com/en/resources/technical-articles/common-inter-ic-digital-interfaces-for-audio-data-transfer.html)
  and [EDN copy](https://www.edn.com/common-inter-ic-digital-interfaces-for-audio-data-transfer/), and
  [Mouser's PCMD3180](https://www.mouser.com/datasheet/2/405/1/pcmd3180-2402575.pdf)
- Five web searches, with sigrok's sites and code hosts shut out; of other pages I saw only the summaries
- `env.sh` beside the clone, which names the temporary folder; the output of `sigrok-cli --version` and `--show`
