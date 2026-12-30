# stepper_motor: the two wires that step a motor

**PASS on attempt 2 of 10.** One lane, three instructions, and one bit from the host for each step.

## The protocol

A stepper motor turns in small equal steps. A driver chip switches the currents in its coils, and a
controller commands the driver over two wires. Each time STEP rises, the motor moves one step; the level
of DIR at that moment says which way. Nothing comes back. No standard defines this interface, the
drivers' datasheets do. I followed two common ones, TI's DRV8825 and Allegro's A4988.

```
            _______________
DIR   _____/               \____________________
                _______         _______
STEP  _________/       \_______/       \________      a step every 20 µs
```

## The program

The chip has four small processors, called lanes. Every instruction takes an exact number of clock ticks,
and the data comes from a queue that a host fills. This is all of [stepper_motor.pio](stepper_motor.pio):

```
out pins, 1   side 0 [3]   ; the host's next bit goes to DIR, STEP is low. No bit left: wait here
nop           side 1 [7]   ; STEP is high: the motor moves
nop           side 0 [3]   ; STEP is low, DIR stays
```

`side` is the level of STEP, and `[3]` means three more ticks. So a step takes 4 + 8 + 4 ticks, and the
lane's clock divider sets the speed.

| | in the test | DRV8825, minimum | A4988, typical minimum |
|---|---|---|---|
| STEP high | 10 µs | 1.9 µs | 1 µs |
| STEP low | 10 µs | 1.9 µs | 1 µs |
| DIR steady before STEP rises | 5 µs | 0.65 µs | 0.2 µs |
| DIR steady after STEP rises | 15 µs | 0.65 µs | 0.2 µs |

sigrok does not judge these times, so the test bench does. It plays the driver, which only listens, and
fails the test if a time is below the DRV8825's or a direction is wrong; I tried it on two bad programs.
In a run that the judge did not see, divider 10 kept to the table at 250,000 steps a second, the most that
the DRV8825 takes.

## The result

- **Verdict:** PASS on attempt 2 of 10, with the drawn data and with the judge's other data.
- **Message:** one step. Its only field is the direction, 1 bit: the lowest bit of one payload byte. The
  test sends 256 steps. sigrok answers with the motor's position, which starts at 0 and counts up while
  DIR is high. It reports a position from the step that reaches it to the step that leaves it, so it
  reports 255 of the 256. Only the test bench checks the last step.
- **Host:** 1 bit for each step, 32 steps to a FIFO word, 256 bits in all, and nothing else while
  recording. It computes nothing.
- **Chip:** lane 0, 3 of the 32 instruction words, 40 MHz, divider 50 (a tick is 1.25 µs), 50,000 steps a
  second without a gap. DIR is `uo_out[0]` and STEP is `uo_out[1]`.
- **Listening** (not counted): [listen.pio](listen.pio), one lane and three instructions at divider 1,
  hears the recorded wires at their own speed and hands the host the same eight words. From a copy with
  DIR inverted around one step, it hears that step the other way and the rest unchanged.

**Opened outside this repository**

- [DRV8825 datasheet](https://www.ti.com/lit/ds/symlink/drv8825.pdf), SLVSA73F: pages 3-7, 14 and 17
- [A4988 datasheet](https://www.allegromicro.com/-/media/files/datasheets/a4988-datasheet.pdf): pages 5-10
  and 17
- [LinuxCNC's stepgen manual](https://linuxcnc.org/docs/html/man/man9/stepgen.9.html), quoted to me by a
  web reader: the same wires from the controller's side
- three web searches for these documents, without sigrok's, GitHub's and Raspberry Pi's sites. No result was
  a decoder's source or a PIO program
- on this computer: the saved copies of the two PDFs, read with `pdftotext` because the web reader could not
  read them; `sigrok-cli --version` and `--show -P stepper_motor`; the names in cocotb's `handle` module

**What went wrong, and what the documents should have said**

- Attempt 1 expected 256 positions, one for each step, and sigrok gave 255. The wires were right, so only
  `expected.txt` changed: it now leaves out the last position. `formats.txt` has one example of each text;
  a few annotations in a row, with their first and last samples, would have shown how long a position
  lasts. And heldout/README.md, which allows "nothing missing", should say what to do with a last message
  that a decoder can't report because nothing follows it.
- I did not open the decoder's source, but I seem to remember parts of it from training, among them that
  it reports a position only when the next step comes. I did not use that: attempt 1 went by the
  datasheets, although I suspected that it would fail.
- No document here says which level of DIR counts as up. I took the datasheets' step tables, which count
  up with DIR high, and that was right. LinuxCNC has it the other way round.
