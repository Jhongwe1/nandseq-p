# MDIO

**PASS on attempt 2 of 10.** The chip does the whole protocol; the host only sends the fields of each frame.

## The protocol

An Ethernet controller (the *station*) uses MDIO to read and write registers in the chips that drive the
cable (*PHYs*). There are two wires: MDC, a clock from the station, and MDIO, data in both directions. A
frame is 64 bits, one per clock:

| PRE | ST | OP | PHYAD | REGAD | TA | DATA |
|---|---|---|---|---|---|---|
| 32 ones | 2 bits: kind of frame | 2: read or write | 5: which device | 5: which register | 2: `10` | 16 |

In a read, the device sends DATA. During TA the wire changes hands: the station lets go, then the device
pulls the wire low. IEEE 802.3 has two kinds of frame. Clause 22 (ST `01`) is the one above. Clause 45
(ST `00`) has more registers and needs two frames: one tells the device the address of a register, the next
one reads or writes it. Its two address fields are called PRTAD and DEVAD.

## What was sent, and by whom

The message is a frame. The chip sent 38: 10 of Clause 22, and 14 pairs of Clause 45. ST, OP, both addresses
and DATA come from the payload. In a pair, the second frame must go to the same device as the first, so its
ST, PRTAD and DEVAD are not open. DEVAD takes all 32 values, also those that the standard keeps for later.

- **Host:** one 32-bit word per frame. In a write or an address frame, 30 bits are fields (ST, OP, PHYAD, REGAD,
  DATA); in a read 14, because DATA is not the host's. The rest is 0. It computed nothing: MDIO has no checksum.
  ST is among them because it is a field that varies: it says which clause the frame follows.
- **Chip:** MDC, the 32 ones, TA, when to drive MDIO and when to let go, one idle clock after each frame, and
  the gaps. It tells a read from a write by the first bit of OP. It returns each frame's DATA to the host.
- **Test bench:** all the devices. They see only the two wires, and answer 25 or 300 ns after the clock edge.

One lane, 23 of the 32 instructions, 40 MHz, divider 4. MDC is on `uo_out[0]`, MDIO on `uio[0]` with a
pull-up. MDC runs at 2.5 MHz, the most that the standard allows. The test also fails if the chip breaks the
standard's times for MDC and MDIO (22.2.2.11, 22.3.4).

**Listening** (not counted) works, at full speed and with both sets of data: `listen.pio`, two lanes, 16
instructions, divider 1. Run `make -C heldout run P=mdio` first, then `make -C heldout listen P=mdio`.

## What went wrong

- Attempt 1: `expected.txt` was wrong, not the chip. Both attempts judged the same recording, bit for bit. The
  decoder sums up a frame in one line, which I had begin at ST. It begins at PRE, and so sorts earlier.
- Listening: a device may change MDIO right after MDC rises, before a lane that waited for the rise can look.
  A second lane now delays MDIO by 3 cycles.

## What this repository's documents should have said

- `formats.txt`: which samples each annotation covers, since the order of `expected.txt` depends on it. One
  whole message in the judge's order would do.
- `host.load_frames` ORs the caller's `execctrl` into the program's, and `isa.execctrl()` has `wrap_top=31`. So
  `execctrl(jmp_pin=...)` alone undoes the program's `.wrap`; add `wrap_top=0`. (`listen` in
  `controls/test_controls.py` does not, and works only because empty memory is `jmp 0`.)
- `host.load_frames` ignores a program's `.clock_div`: give it `clkdiv` too.

## Opened outside this repository

- IEEE 802.3-2005 Section Two (Clause 22): https://d2cpnw0u24fjm4.cloudfront.net/wp-content/uploads/802.3-2005_section2.pdf
- IEEE draft P802.3ae/D5.0, Clause 45: https://www.ieee802.org/3/ak/public/jan03/WP2p0_cls45.pdf
- NXP AN14509: https://www.nxp.com/docs/en/application-note/AN14509.pdf; its web version had no text:
  https://docs.nxp.com/bundle/AN14509/page/topics/mdio_interface.html
- ST TN1305: https://www.st.com/resource/en/technical_note/dm00657637-network-management-interfaces-stmicroelectronics.pdf
- No answer from https://opencores.org/websvn/filedetails?repname=1000base-x&path=/1000base-x/trunk/doc/802.3-2008_section2.pdf
  and http://magrawal.myweb.usf.edu/dcom/Ch3_802.3-2005_section2.pdf
- Six web searches, of which I saw the summaries; `sigrok-cli --show -P mdio`; this session's `env.sh`. Claude
  Code's page reader, a helper agent, fetched the links above; it did nothing else.

I opened no decoder source, no sigrok test and no PIO program for MDIO. From training I do remember a fragment of
the decoder: it keeps a single Clause 45 address. With pairs of frames that makes no difference.
