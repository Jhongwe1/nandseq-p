# em4305: the commands of an RFID reader

**PASS on attempt 5 of 10, without host coding.** In both sets of data the decoder says exactly what `expected.txt`
says, 5202 and 4624 annotations. But 2 of the 168 commands it can't read to the end, although they follow the
datasheet, and `expected.txt` says that too (see "What the decoder misses").

NANDseq-P is a chip with four "lanes": small processors that run up to 32 instructions each and drive pins, like the
PIO of a Raspberry Pi Pico.

**The message.** A 125 kHz reader powers RFID tags like the EM4305 (in animals, in access cards) with its magnetic
field, and talks to them by switching the field off briefly. A message is one command: Read Word (address), Write
Word (address, 32 bits), Login (32-bit password), Protect (32 bits) or Disable (32 ones). It starts with 55 periods
without field and a "0"; then come its fields, with parity bits. A "1" is 32 periods of field, a "0" 18 on and 23
off. Then the field stays on while the tag answers (not on this wire). The payload chooses the commands, addresses
and data: 84 commands a set.

**What the host sent.** The fields of each command, parity included, in whole bytes (the chip drops the filling): Read
Word 11 bits, Write Word 55, the others 48. For the drawn set that is 3952 bits. It computed the parities: 1 for the
command, 1 for the address, 12 for the data. The chip makes the rest: the first field stop, the "0" in front and the
one after the data, each bit's on and off, 33 ms of field for the answer, and the 125 kHz.

**Lanes, instructions, clock.** Two lanes, 31 of 32 instructions: `em4305` (29) switches the field on one pin, and
`coil` (2) makes it 125 kHz on the pin that the decoder reads. The chip runs at 250 kHz, so that the simulation takes
1.5 minutes; at 40 MHz the clock dividers would be 320 and 160 (not simulated).

**What the decoder misses.** `expected.txt` follows it, by rules in `test_em4305.py` that work on the payload:
- For it, more than 300 periods of field end a command. The datasheet allows more: a byte can end in 1s and have
  parity 1, and the next can start with 1s. Each set has one command with ten 1s in a row, 338 periods: in the drawn
  set number 72 (from 0; Protect, D3FEC0ED), in the other number 0 (Login, FF8F25E1). It shows only the bits before
  the ten 1s, and would with any reader.
- Of a Read Word it shows the bits but no fields, and not a 1 at the end, which the field that stays on hides.
- It shows bytes with the first bit highest (the datasheet sends the lowest first), calls the data rate RF/32 "Unused",
  and reads two codes of the configuration word the wrong way round. Its EM4100 option is off: that is another
  tag's data format, and our data is random.

In the test, a tag that follows the datasheet hears all 168 commands, with every time and parity right.

**The listener.** `listen.pio` (15 instructions, one lane) hears the recording, and the host gets all 84 commands
back, number 72 too. From a copy with two bits swapped it gets them swapped.

**What went wrong.** Attempts 1 to 3: the decoder found one field stop and nothing else. I had given it the field as
on and off (1 = on, then 1 = off, then with less field before the first command). It wants the coil's signal,
125 kHz that stops in the field stops, and `coil` makes that with two instructions. Attempt 4: it read every command,
but I had guessed its words. I replaced the guesses by rules, and comparing them with its output showed the
300-period limit.

**What the documents should have said**
- `formats.txt`: what the wire carries (here the coil's signal, not on and off), and the texts for Protect and Disable.
- `isa.md`: `isa.execctrl()` sets WRAP_TOP to 31 by default, and `load` ORs it with the program's: give `wrap_top=0`.
  (The UART receiver in `test.py` doesn't. It works because unused instruction memory is 0, a jump to 0.)
- `isa.md`: a lane can't invert the level of its output pin; another lane with `mov pins, ~pins` can.
- `isa.md`: `one` and `zero` are numbers to the assembler: `jmp pin, one` jumps to address 1, without an error.
- The simulation does about 13,000 clock cycles a second here, so a slow clock saves much time.

**What I opened outside this repository.** `sigrok-cli --show -P em4305`; two web searches for the datasheet (their
results listed Flipper Zero and Proxmark pages, which I did not open); and
- https://www.emmicroelectronic.com/sites/default/files/products/datasheets/4205-4305-DS-01.pdf: the datasheet,
  version 6.0, where the protocol comes from
- https://www.emmicroelectronic.com/sites/default/files/products/datasheets/an604010.pdf: application note 604010
- https://www.emmicroelectronic.com/product/lf-animal-access-ics/em4205-em4305: the product page
- https://dtsheet.com/doc/1423916/em4205-em4305-data-sheet: a title page
- https://www.electronicsdatasheets.com/download/51b585dfe34e24ed2e000073.pdf?format=pdf: a parts list
- https://www.emmicroelectronic.com/sites/default/files/products/datasheets/4205-4305-FS.PDF: not found

I opened no decoder source, sigrok test, PIO program for this protocol, or other session's work. From my training I
remembered Proxmark3's timings for these tags, and vaguely that the decoder looks at edges. The timings here are the
datasheet's.
