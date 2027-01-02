# USB Power Delivery (`usb_power_delivery`)

**PASS at attempt 2 of 10.** The listening program works too (not counted).

## What the message is

Two USB-C devices agree on voltage and current by sending messages over CC, one wire of the cable. Each message is
one packet:

| preamble | start (SOP) | header | data objects | CRC-32 | end (EOP) |
|---|---|---|---|---|---|
| 64 bits, 0101… | 4 symbols | 16 bits | 0 to 7, of 32 bits | 32 bits | 1 symbol |

From header to CRC, every 4 bits become a 5-bit symbol (4b5b). Each bit is BMC: the level changes at the start of
the bit, and once more in the middle of a 1. Both devices use the same wire, so a sender waits until it is idle, and
lets go of it after the packet. The receiver answers each message with a short one, GoodCRC.

The chip sends 20 messages, and the test bench is the other device: it decodes each one and answers. Type, roles,
revision, number of objects and the objects come from the payload, without the values that the specification forbids.
MessageID starts at a value from the payload and then counts, as it must. Before sigrok sees anything, the test checks
every edge on CC against a waveform computed from the specification, to the clock cycle.

## Who does what

The chip has four small processors, the lanes. They share a memory of 32 instructions, and get data from the host, a
microcontroller, through a queue, the FIFO.

- **Host:** 48 bits for each message plus 32 for each object: header, objects, CRC. That is 1344 bits for the 20
  messages, and host.json counts the same. It computes the CRC-32, nothing else.
- **Chip:** everything else, with all 4 lanes and 30 instructions, at 38.4 MHz (128 cycles a bit, 300 kbit/s).
  `pd_frame` waits until CC has been idle for 27 µs and sends preamble, SOP and EOP; `pd_code` does 4b5b, `pd_shift`
  and `pd_bmc` the bits. CC is `uio[0]`. The lanes pass bits to each other on `uo_out[0..6]`: leave those unconnected.
- **Two things to know.** The packet ends when the FIFO is empty, so the host must keep up (33 µs a byte) and wait
  for the answer before the next message. And once, before the start, the host makes the lanes run 30 more instructions
  from the .pio file, which load two constants: the 4b5b table, and the bits of preamble, SOP and EOP.

**Not covered:** Extended Messages, packets to the cable itself (SOP', SOP''), resets. The objects are random numbers,
so a real device would refuse most of them. A real CC wire swings by 1.1 V only: it needs a driver circuit.

## Listening

`listen.pio` (4 lanes, 30 instructions, and the chip's pattern detector to find SOP) hears the recording on `ui_in[3]` and hands
the host header, objects and CRC of all 40 packets, answers included, with a mark after each EOP. From a copy with one
bit inverted it hears exactly that, and the CRC is wrong. In short tests it also read bits of 110 to 160 cycles; the
specification allows 116 to 142.

## What went wrong

- **Attempt 1 failed** for two reasons. sigrok writes symbols as `0xC`, and I had guessed `0xc`. And the last packet was
  missing: sigrok seems to report a packet only when the wire moves again, and my recording ended on an idle wire. Now
  the bench unplugs the cable at the end, so CC falls.
- My first designs needed 36 to 41 instructions. What helped: most 4b5b symbols come in pairs that differ in one bit,
  so the table fits one 32-bit register.

## What the documents should have said

- `formats.txt`: one example with a letter for each hex number, since the case counts.
- `judge.py` or README: a decoder may need one more edge after the last message.
- README, rule 5: may an empty FIFO end a message, and do constants loaded once count as host coding? I took the
  first as allowed (Raspberry Pi's `spi_cpha0_cs` does it) and the second as part of the program.
- `host.load_frames`: it ORs `execctrl` into the program's own, so `isa.execctrl(jmp_pin=…)` silently turns `.wrap`
  off unless `wrap_top=0` is given. `listen` in `test_controls.py` does just that.

## Opened outside this repository

- USB Power Delivery Specification R3.0 V1.1, chapter 5 and parts of 6, from
  [TI's forum](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/138/USB_5F00_PD_5F00_R3_5F00_0-V1.1-20170112.pdf).
  [usb.org](https://www.usb.org/document-library/usb-power-delivery) offers R3.3, but
  [the file](https://www.usb.org/sites/default/files/USB_PD_R3.3_V1.0.zip) was too big for my web reader. Two web
  searches led there.
- `sigrok-cli --show -P usb_power_delivery`; of the installed cocotb, `clock.py`, `Makefile.inc` and `Makefile.icarus`.
- Not the decoder's source, sigrok's tests, other results, or a PIO program for USB PD. I met none by accident.
