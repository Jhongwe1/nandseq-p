# MCS-48: the chip fetches instructions from an external ROM

**PASS on attempt 1 of 10.** No host coding.

## The protocol

Intel's MCS-48 processors (8048, 8039 and others) are 8-bit microcontrollers of the 1970s. When the program is in an
external ROM, they fetch it over 14 wires, at most one byte in each machine cycle. BUS carries the lower 8 bits of the
address and then the instruction, P20-23 the upper 4 bits of the address. When ALE falls, a latch next to the ROM keeps
the lower 8. While /PSEN is low, the ROM drives BUS.

```
tick    0     3       7     10              18      22  24          30     1 tick = 1/30 of a machine cycle
ALE     /‾‾‾‾‾‾‾‾‾‾‾‾‾\_____________________________________________/
/PSEN   ‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾\_______________________/‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾
BUS     ------<A0-7, chip>---<     instruction, ROM    >------------     the chip reads it at tick 18
P20-23  1111<               A8-11, chip                >    1111
```

**The message** is one fetch: a 12-bit address from the processor and 8 bits from the ROM. sigrok shows `0F9D:5C`.

## Who does what

The chip is the processor; the test bench is the latch and the ROM.

- **Host:** sends the 12-bit address of each fetch, computes nothing, and gets the instruction back. Two addresses share
  a 32-bit FIFO word, so a fetch takes 16 FIFO bits, 4 of them unused.
- **Chip:** does the rest: ALE, /PSEN, turning BUS round, and 1111 on P20-23 between fetches, as Port 2 has after a
  reset. ALE never stops: a cycle without an address from the host has no /PSEN, as when an 8048 runs from internal memory.
- **Used:** one lane, 12 of 32 instructions, 40 MHz, divider 2. That is a 10 MHz crystal; Intel allows 1 to 11.
- **Payload:** 2 bytes for an address (12 bits count), 1 for the instruction. In the drawn data, fetch 29 repeats the
  address of fetch 6, so the ROM gives the same byte again and the payload's byte is not used.
- **A12** is not connected. sigrok calls it optional, but the MCS-48's program counter has 12 bits. sigrok's help
  describes A12 as an I/O pin that software drives.

The test asks more than the judge: its ROM is as slow as Intel allows, and the chip's edges must meet Intel's limits (ALE
is high for 350 ns, at least 180; /PSEN is low for 600, at least 400). Nine broken copies of the program all failed it.

## The other direction

`listen.pio` (one lane, 10 instructions) hears the 32 recorded fetches and hands the host address and instruction in one
word. With D0 inverted during the first fetch, it hears those two bits change and nothing else. The chip has 13 free
inputs for 14 wires, so ALE is not connected: the lane keeps its last four looks at BUS, and when /PSEN falls, the oldest
is the address. The test plays at a quarter of the speed, because the host reads slowly. At full speed I tried only the
first four fetches, in a test that is not kept here; it heard them.

## Sources

- Intel, *MCS-48 Family of Single Chip Microcomputers User's Manual*, September 1980:
  [text](https://archive.org/stream/manualsonline-id-beac89be-4e7a-48ba-be6c-f08ec4ae1f7d/beac89be-4e7a-48ba-be6c-f08ec4ae1f7d_djvu.txt),
  which a web reader quoted to me (fetch cycle 3.1, pins 2.2, timing chapter 6), and four single pages:
  [60](https://audio.manualsonline.com/manuals/mfg/intel/mcs48.html?p=60),
  [61](https://audio.manualsonline.com/manuals/mfg/intel/mcs48.html?p=61),
  [70](https://music.manualsonline.com/manuals/mfg/intel/mcs48.html?p=70),
  [162](https://auto.manualsonline.com/manuals/mfg/intel/mcs48.html?p=162).
- A. Läuger, [*Grokking the MCS-48 System*](https://devsaurus.github.io/mcs-48/mcs-48.pdf), 2021, which reprints Intel's
  text and figures. The test's limits are from its page 26 (8048AH). I read the saved PDF myself.
- Did not load: [data sheet 270053](https://www.kutilovo.cz/vincom/sheets/115801.pdf),
  [manual of 1978](https://ftp.mirrorservice.org/sites/www.bitsavers.org/components/intel/8048/9800270D_MCS-48_Family_Users_Manual_Jul78.pdf),
  [MCS-48.pdf](https://mipsa.p.lodz.pl/docs/ext/MCS-48.pdf), manualslib.com/manual/1336917 (pages 79, 157, 166).
- Other files: the session's `env.sh`, and the output of `sigrok-cli --version` and `--show`.

I met no decoder source, no sigrok tests and no PIO program for this protocol.

## What went wrong, and what the documents should have said

- The program has not changed since its first simulation. Before that, it did not assemble: `mov pindirs` needs
  `.pio_version 1`, and so does `wait jmppin`. docs/isa.md should say so.
- My check of the edges was wrong for the first edge it saw, and for two wires that change on the same clock. Broken
  copies of the program showed it.
- `host.load_frames` ORs the caller's EXECCTRL into the program's, and `isa.execctrl()` has wrap top 31 by default, so the
  program loses its wrap. Pass `wrap_top=0`. The `listen` example and `test_uart_rx` lose theirs, and work only because
  the empty memory behind the program holds `JMP 0`.
- docs/isa.md could say: with autopull on, `jmp !osre` asks whether the host has sent a word. `STATUS` does not count the
  word that is already in the OSR.
- heldout/README.md counts the 15 wires that lanes can drive. A listener has only 13: uio and ui_in[7:3].
- The prompt does not say what to do when a field depends on an earlier one, like a ROM read twice at one address.
- The only example in formats.txt, `1051:80`, has no letter, so capitals for A-F were a guess. It was right.
