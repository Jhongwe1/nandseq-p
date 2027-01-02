# ST7735: bytes for a small display

**PASS on attempt 5 of 10**, with both of the judge's data sets and without host coding. But the test sends only 16 of
the display's 54 commands, and 5 of the others are missing only because of sigrok's decoder: see "Which values".

**The message.** The ST7735 is the controller chip of many small colour displays. It takes bytes over four wires, its
"4-line serial interface". The smallest unit, a "data packet", is one byte and the flag D/CX, 9 bits together:

```
CSX   ~~\___________________________________/~   uo_out[1]  select: low for one packet
SCL   _____/~\_/~\_/~\_/~\_/~\_/~\_/~\_/~\____   uo_out[0]  clock: the display reads SDA at each rise
SDA   --=<D7><D6><D5><D4><D3><D2><D1><D0>-----   uio[0]     the byte, highest bit first
D/CX  ================ 0 or 1 ================   uo_out[2]  0: the byte is a command, 1: a parameter or pixels
```

**The chip** makes all of this with one of its four lanes (small processors) and 10 of its 32 instructions, at 40 MHz.
One character above is one clock cycle, 25 ns, so SCL runs at 10 MHz. After the last bit the lane lets go of SDA,
because the display answers on that wire after a command that reads. sigrok does not look at times, so the test compares
every edge with the datasheet's minimum times (table 8.3.1). The closest is the clock period: 100 ns, and 66 are needed.

**The host** puts 16 bits a message into the lane's queue: D/CX as a byte of its own (0 or 1), then the byte. It computes
nothing. For 128 messages, 105 of them commands, that is 2,048 bits. It writes nothing else while the chip sends.

**Which values.** The payload fills D/CX first, because it is on its wire before the byte, and then the byte. A parameter
is skipped when none is due (sections 9.4 and 9.5), and so is a command that the datasheet does not define. Of the 54
that it defines, the test leaves out 38:
- 11 that read. They are complete only with the display's answer, and this program only sends.
- 22 others from B0h up. They are "for factory use" (note 3, page 79), though real drivers send some of them.
- **5 that the datasheet allows, because of the decoder.** 35h crashed it. I left out 26h, 34h, 38h and 39h untried, as
  likely to do the same: Adafruit's driver lacks three of them, and 34h is the counterpart of 35h. The prompt has no
  rule for such a value.

The chip itself sends any byte: in attempts 1 to 4 the test's own check read every byte from the pins correctly.

**What went wrong.** Before the first attempt, two mistakes in my test: it read `samples.bin` before all of it was
written, and its check missed two wires that change in the same clock cycle, which I found by damaging a recording on
purpose. Then attempts 1 to 4 failed, all in the same way: the decoder stopped with a `KeyError` at a command that it
does not know, A4h (not defined), 0Ah (reads), DEh (factory use) and 35h. Each time I changed only which values the test
picks, and before attempt 5 also their number, from 64 messages to 128. `st7735.pio` is the same in all five.

**What the documents should have said**
- `formats.txt`: which commands this decoder knows, and that it crashes on all others. Its one example, `01`, does not
  show either that hex digits are capitals (`2A`).
- `prompt.md`: what to do with a value that the specification allows and the decoder can't read.
- `harness.py`: `samples.bin` is complete only after the simulation. A test that checks its pins must watch `dut.sample`.
- `sw/nandseq/host.py`: `load_frames` ORs `execctrl` into the program's own, and `isa.execctrl()` sets WRAP_TOP to 31
  unless told otherwise. So `isa.execctrl(jmp_pin=...)` loses the program's wrap, as for `uart_rx` in `test.py` and
  `test_controls.py`. It does no harm there, because empty memory is `jmp 0`. Pass `wrap_top=0`.

**Not shown.** A real display needs 120 ms of rest after some commands, such as 01h (reset). The host decides when to
send, and the test does not wait.

**Listening** (not counted): `listen.pio`, 16 instructions on one lane, hears the recording at an eighth of its speed and
gives the host the same 128 messages. In a damaged copy it hears an inverted bit as inverted, ignores a wrong D/CX
before the eighth bit, and drops a byte that CSX cuts short, as sections 9.3.1 and 9.4 say.

**Opened outside this repository.** A helper agent of Claude Code fetched the pages and did nothing else.
- Sitronix, ST7735 datasheet V2.1, the link in `sigrok-cli --show`:
  http://www.displayfuture.com/Display/datasheet/controller/ST7735.pdf (one web search too; I opened none of its results)
- Adafruit's Arduino driver, only for its list of commands:
  https://raw.githubusercontent.com/adafruit/Adafruit-ST7735-Library/master/Adafruit_ST77xx.h,
  https://raw.githubusercontent.com/adafruit/Adafruit-ST7735-Library/master/Adafruit_ST7735.h and
  https://raw.githubusercontent.com/adafruit/Adafruit-ST7735-Library/1.2.0/Adafruit_ST7735.h
- The session's `env.sh`, which sets the temporary folder.
- By accident, one line of the decoder's source: the judge prints the decoder's error, and with it line 159 of `pd.py`,
  `self.put_desc(desc_ss, desc_es, current_cmd, current_data)`. I used only the command's number in the `KeyError`.
