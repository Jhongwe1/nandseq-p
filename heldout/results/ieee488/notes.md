# IEEE 488 (GPIB, HP-IB)

**Verdict: PASS, at attempt 2 of 10.** The host sends only the fields of a message; the chip does the rest.

**The protocol.** This cable has connected laboratory instruments to computers since the 1970s: 16 signal wires, up
to 15 devices. Eight wires (DIO1-8) carry a byte. Three (DAV, NRFD, NDAC) pass it on at the speed of the slowest
receiver. While the wire ATN is low, the byte is a command from the controller to every device. While it is high,
the byte is data, from the device that was told to talk to those that were told to listen. EOI low marks the last
data byte. A low wire is a 1.

**The message** is one addressed transfer. With ATN low: `3F` (nobody listens), `40` + talk address, `20` + listen
address, `60` + secondary address (a part of the listening device). With ATN high: four data bytes, EOI low during
the last. The open fields are three addresses of 5 bits (31 is not allowed) and four bytes: 47 bits. The standard
sets no number of data bytes; four is a constant of the program. The test sends 16 messages, 752 random bits.

**The host** sent 56 bits for each message: the 47, and 9 zeros that fill the addresses up to bytes. It computed
nothing; the protocol has no checksum. While recording it also wrote one register (32 bits) to start the program.
Before that it loaded the program and set five wires high: the chip's outputs are 0 after a reset, and here 0
means "on".

**The chip** has four small processors, called lanes, that run programs in the language of Raspberry Pi's PIO. This
one takes two lanes and 29 of the 32 instructions, at 40 MHz with a divider of 11. Lane 0 (20 instructions) makes
the commands, puts every byte on the wires and drives ATN and EOI. Lane 1 (9 instructions) clears the bus once, as
a controller must (IFC low for 141 us, then REN low). After that it moves DAV: low when all receivers are ready, high
when all have the byte. The test bench plays the receiver on NRFD and NDAC, with random delays of up to 3 us, and
heard the same 16 messages. It also measures the standard's shortest times on the wires: a byte settles for 2.2 us
(2 needed), and ATN is low for 2.2 us before the first command (2 needed). All 16 wires are connected; the
decoder's `clk` belongs to Commodore's serial bus. Its option `delim` is `none`, because the data is not lines of text.

**The other direction.** `listen.pio` (one lane, 15 instructions, 40 MHz) hears the recording and hands the host the
same 7 bytes of all 16 messages. From a copy with one data bit inverted, the host gets that bit inverted.

**What went wrong, and what the documents should have said**

- Attempt 1 failed on a letter: the decoder writes the data byte D2 as `[d2]`, and I had written `[D2]`. All else was
  right. `formats.txt` should show bytes that are not printable, and whether hex letters are small or capital.
- I did not open the decoder's source or sigrok's tests, but I know something of the decoder from training. Three
  things in `expected.txt` came from that memory, not from a document: small letters in raw bytes, the name `TAB` for
  the byte 09, and that the EOI mark begins when the wire goes low, before the byte is valid.
- The standard is not free. I used a chip's manual that reprints its tables and state diagrams.
- A label can't be named `clear` or `next`: "unknown instruction". `isa.md` could list the assembler's keywords.
- `isa.execctrl()` sets the end of the loop to 31, and `load_frames` merges that into the program's `.wrap`, which is
  then lost. `host.py` should say so. I read it in time: `test_listen.py` passes 0.

**Limits.** With no device on the bus the bytes go nowhere, and the chip does not notice. A real bus needs driver
chips (48 mA).

**Opened outside this repository**

- Used: [CB7210.2 User's Guide](https://mccdaq.bentech-taiwan.com/GPIB/CB7210.pdf), chapters 1 and 4;
  [NI, GPIB messages](https://ni.com/en/support/documentation/supplemental/06/gpib-messages.html).
- Not used: [TNT4882 data sheet](https://xdevs.com/doc/National/GPIB-USB-B/TNT4882.pdf).
- Not readable: [HP tutorial](https://www.hpmemoryproject.org/an/pdf/hp-ib_tutorial_1980.pdf),
  [its copy](https://bitsavers.org/pdf/hp/hpib/TutorialDescrOfHPIB.pdf),
  [NI, LabVIEW](https://www.ni.com/docs/en-US/bundle/labview-api-ref/page/functions/gpib-multiline-interface-messages.html),
  [TNT4882 manual](https://ni.com/docs/en-US/bundle/tnt4882-programmer-reference/resource/370872a.pdf),
  HP 8340B manual, pages [89](https://www.manualslib.com/manual/3396741/Hp-8340b.html?page=89),
  [90](https://www.manualslib.com/manual/3396741/Hp-8340b.html?page=90),
  [91](https://www.manualslib.com/manual/3396741/Hp-8340b.html?page=91),
  [Keithley 2016 manual, page 255](https://www.manualslib.com/manual/901257/Keithley-2016.html?page=255).
- Seven web searches (their summaries only), `sigrok-cli --show`, and `../env.sh`, the session's temporary-folder setting.
