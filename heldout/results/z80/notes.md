# The Z80 bus, sent by NANDseq-P

**PASS, at attempt 2 of 10.** Attempt 1 was there to learn from, and failed.

**The protocol.** The Z80 is a processor from 1976. It reads its program and moves its data over a parallel bus: 16
address wires say where, 8 data wires carry one byte, and five wires, active when low, say what happens: `/M1` (the byte
is an opcode), `/MREQ` (memory), `/IORQ` (an I/O port), `/RD`, `/WR`. One transfer is a *machine cycle* of 3 or 4 clock
periods; a slow memory stretches it with `/WAIT`. After each opcode the CPU also sends a *refresh* address for dynamic
memory.

**The message** is one instruction: 1 to 6 machine cycles. `LD (0DC96h),HL` has five: it fetches the opcode 22, reads the
address 96 DC, writes L and H. The payload decides what the manual leaves open: which of 697 opcodes (all that it defines,
without HALT, after which nothing follows until an interrupt), the operands, what memory and ports answer, what the
registers hold when they go on the bus, and whether a condition is met.

**The chip** is the CPU; the test bench is the memory, the ports and `/WAIT`. NANDseq-P has four small processors
("lanes") that share 32 instructions. `z80.pio` takes **one lane, all 32 instructions, and 40 MHz**: 10 cycles are one
clock period of a 4 MHz Z80A. The program makes every edge, waits for `/WAIT`, takes and releases the data bus, and counts
the refresh address. The test checks 11 limits of the Z80A's data sheet at every edge.

**The host sent** 8 bits for each machine cycle (A1, A0, a zero, and 5 bits for its kind) and 8 more for a byte to write:
8 to 64 bits a message. Filler completes the 32-bit FIFO words. In all: 79 messages and
one more fetch, 1312 bits, 40 of them filler; 72 random bits went out on the data wires. **It computed** no checksum, because there is none, but what a CPU knows: the
cycles of each instruction, addresses, and results such as that of `INC (HL)`. (The test knows beforehand what memory
answers; a real host waits for the byte, which the chip hands it after each transfer.) Kind, address and byte are the
fields of a transfer, and the host sent no level, edge or time. So I count this as a pass, not "pass with host coding".

**What is not there**
- 14 of the 16 address wires: the bus has 29 wires, the chip 15 outputs. With only A0 and A1 the decoder gives no
  address, so the judge compared none. Only my test checks those two wires.
- A steady clock: the host is slow, so after at most four transfers the CPU stands still for up to 55 µs. The CMOS Z80
  allows that ("DC to 20 MHz"), the first NMOS one did not (2 µs).
- The periods in which the CPU works inside and the bus rests (7 in `ADD HL,BC`), interrupts, and bus requests.

**What went wrong**
- Attempt 1 sent every instruction once, from a list, because formats.txt shows 42 texts of hundreds. It showed: no
  addresses; a byte is given only when the next transfer ends, so never the last one; and three texts that are not the
  manual's: none for `CALL PO,nn`, and `PUSH HL` for `PUSH IX` and `PUSH IY`. So the test now expects no addresses, and
  sends one more fetch at the end, which expected.txt leaves out. The three texts stay as in the manual: **a draw with one
  of them would fail.** Neither of the two data sets had one.
- Two simulations before that failed through mistakes in my test, not in the program: too few random bits, and the start
  of a write taken for a refresh.
- A label called `next` gave "unknown instruction 'public'": it is a word of the assembler.

**What the documents should have said**
- docs/isa.md: which words the assembler keeps for itself (`next`, `one`, `left` and others).
- heldout/formats.txt: that two address wires give no `addr`, and that `iord` and `iowr` look like `memrd`.
- heldout/README.md: what to expect where the decoder contradicts the specification, and that a decoder may hold back the
  last item until something follows.

**The listener**, after the PASS: `listen.pio` (one lane, 21 instructions) hears the recording on all 13 free inputs,
without `/M1` and `/IORQ`: a read before a refresh was a fetch, and a transfer without `/MREQ` is I/O. At a quarter of the
speed it gave the host all 138 machine cycles, and from a copy with one wrong bit the same with that bit wrong.

**Opened outside this repository**
- Zilog, *Z80 CPU User Manual* UM008005-0205, for cycles, edges and instructions (redirects to archive.air.cit.tum.de):
  https://archive.air.in.tum.de/pub/Main/TeachingWs2009Echtzeitsysteme/um0080.pdf
- Zilog, *Z80 CPU Product Specification*, March 1978, for the limits in ns:
  https://bitsavers.mirrorservice.org/components/zilog/z80/03-0027-02_Z80_CPU_Product_Specification_Mar78.pdf
- Z8400/Z84C00 summary, for "DC to 20 MHz": https://nonprod.docs.rs-online.com/f6da/0900766b800311d1.pdf
- A table of opcodes: http://clrhome.org/table/
- Tried, not read: https://www.zilog.com/docs/z80/um0080.pdf and UM0080.pdf (lead to another page),
  https://www.mouser.com/datasheet/2/450/z8400-36282.pdf (no answer), http://www.z80.info/decoding.htm (expired certificate)
- Two web searches, and the output of `sigrok-cli --show -P z80`. An agent of Claude Code that only reads web pages
  fetched the pages; all code is from this session. I met no source of the decoder, no sigrok test, and no PIO program
  for the Z80.
