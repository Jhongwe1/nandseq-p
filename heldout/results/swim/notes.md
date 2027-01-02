# swim

**PASS, on attempt 2 of 10.** The chip does the whole protocol. The host sends the fields and computes nothing.

**The protocol.** SWIM is the one-wire debug port of ST's STM8 microcontrollers: a debug tool reads and writes
their memory through it. Here the chip is the tool, and the test bench plays the STM8. A resistor holds the wire
high, and both sides can pull it low. A bit takes 2.75 µs and begins with a low: 0.25 µs for a 1, 2.5 µs for a 0.
A frame is a header bit (0 from the tool, 1 from the STM8), 3 or 8 bits, their parity, and an acknowledge from
the other side.

**The message** is one command with everything that belongs to it. The recording has 16, drawn at random:

| Command | What follows it | The host sends |
|---|---|---|
| system reset (7 times) | nothing | 3 bits |
| read (3 times) | byte count N, 24-bit address; then the STM8 sends N bytes | 35 bits |
| write (6 times) | byte count N, 24-bit address, N bytes | 35 + 8N bits |

The host is the computer that feeds the chip. It writes whole bytes, so 3 bits cost it 8: 4,776 bits in all, for
9,215 bit times on the wire. Before each message it waits until the last one is over: everything is sent, IRQ
flag 0 says that the wire is free, and the bytes of a read are here (`swim.pio` forgets to mention those).

**On the chip** run four small processors, the lanes. They share 32 instructions, and this uses all 32. The clock
is 40 MHz, divided by 10, 10, 5 and 323.

- Lanes 0 and 1 run the same code. One sends the commands, the other everything else. They add header and parity,
  and repeat a frame until the STM8 accepts it.
- Lane 2 receives the bytes of a read and acknowledges them.
- Lane 3 sends the pulses that wake the port up, once, and waits for the STM8's answer.

**Limits.** Low speed only. The chip accepts every byte that it reads: it hands the host the parity bit but does
not check it. The STM8 in the recording refuses nothing. In a second test, `refusing`, it refuses two frames in
five, with a clock that is 4 % off.

**What went wrong.** Attempt 1 failed on one missing line in `expected.txt`. The wake-up begins with a low of 16 µs.
The manual defines a "synchronization frame" as 128 clocks of low, which is 16 µs, but I had expected that name only
for the STM8's answer. The judge's message showed me the line; the manual's definition is why I added it. The signal
stayed as it was. Before that, the assembler and the simulation found four mistakes of mine: a label with a reserved
name, two lanes that started one instruction too early, and two in the bench's STM8.

**What the documents should have said**

- `formats.txt`: where on the wire each text begins and ends, because the judge sorts by that. I had to guess that
  the text of a field begins with its first bit, not with the header. Attempt 1 showed that it does.
- `docs/isa.md`, section 4: how to turn `PAD_OEINV` on. After reset a pin has level 0 and direction 0, so that
  bit alone pulls the wire low. This order doesn't: level 1, `PAD_OEINV`, direction 1, level 0.
- `docs/isa.md`: which words can't be labels (`next` is one). Only `asm.py` has the list.
- `load_frames` in `host.py`: it ORs `execctrl` into the program's own settings. A lane that wraps into another
  program needs that register written once more.
- `tb.v`: when the chip lets go of a pin that it drove high, `uio` can show a low that lasts no time at all. A test
  that waits for `ValueChange` must look again after `ReadOnly()`.

**The other direction, not counted.** `listen.pio` (three lanes, 32 instructions) hears the recording on an input
pin and hands the host the same 16 messages. The host gets each frame as one word, picks the field out and checks
the parity. The tests also play a copy with one bit inverted, which the parity shows; refused frames; a message cut
off by a reset; and bits 20 % shorter or longer.

**Opened outside this repository**

- ST's manual UM0470, revision 4, pages 1 to 20 of 39:
  <https://www.st.com/resource/en/user_manual/um0470-stm8-swim-communication-protocol-and-debug-module-stmicroelectronics.pdf>
- The web search that found it, limited to st.com. It showed excerpts of nine other ST pages; I opened none.
- `sigrok-cli --version` and `sigrok-cli --show -P swim`.
- In the installed cocotb: the source of `ClockCycles` and `discover_tests`, the help text of `parametrize`.

I met no decoder source, no sigrok test, no other session's work and no PIO program for SWIM.
