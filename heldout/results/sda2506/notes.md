# sda2506: a memory chip on three wires

**PASS on attempt 2 of 10, with no host coding.** sigrok's decoder read back exactly what was sent: 605 texts,
and 583 in the judge's second run with other data.

## The protocol

The Siemens SDA 2506-5 stores 128 bytes and keeps them without power. Its controller, here our chip NANDseq-P,
uses three wires: a clock, a data wire D that both sides drive, and a chip enable, CE#. While CE# is high, the
controller sends a control word, one bit for each clock pulse, lowest bit first: the address A0-A6 and a control
bit CB, 0 to read and 1 to change the memory. To write, the new byte D0-D7 goes in front. Then CE# goes low, and
the memory acts. An erase sets all bits of a byte to 1, and a write only turns ones into zeros. So a new byte
needs both, and one control word is enough for the two.

## The message, and what the host sent

A message is one whole operation. The test does 32, with random data, and plays the memory.

| Operation | With CE# high | With CE# low | From the host | Sent |
|---|---|---|---|---|
| read | A0-A6, CB = 0 | 8 clock pulses; the memory answers D0-D7 | 16 bits: `0`, address and CB | 10 |
| erase | A0-A6, CB = 1 | D = 1, a start pulse, 12.8 ms | 16 bits: `0`, address and CB | 7 |
| write | D0-D7, A0-A6, CB = 1 | D = 0, a start pulse, 12.8 ms | 24 bits: `1`, new byte, address and CB | 9 |
| erase and write | as for a write | twice: as for an erase, then as for a write | 24 bits: `2`, new byte, address and CB | 6 |

The host is the computer that feeds our chip. It sent 632 bits and computed nothing: there is no checksum, and CB
follows from the operation. Its first byte is not on the wires; it names the operation, and after a `0` CB says
which of the two it is. The program makes the rest: the length of the control word, the clock, CE#, the level of D
when CE# falls, the start pulse, and the 12.8 ms in which the memory works (10 to 20 are allowed). After a read it
hands the host the byte. Of the bits that our chip put on D, 344 were random: addresses and new bytes.

## The chip

NANDseq-P has four lanes: small processors that move pins at exact times and share 32 instructions. This program
takes one lane and 25 instructions. The clock is 400 kHz, so one tick is 2.5 µs. At 40 MHz, divided by 100 in the
lane, the wires do the same; I simulated that with five operations, and the judge has not seen it.

The test's memory checks every time limit of the datasheet that logic levels can show, and 13 versions that I broke
on purpose all failed (not kept here). But it is my reading of the datasheet: no real SDA 2506 has heard this
program. Left out is the "total erase", which needs 5 V on a fourth pin.

## The other direction (not counted)

`listen.pio`, one lane and 31 instructions, heard all 32 operations in the recording, and exactly the other
operation in a copy with one bit inverted. The host must choose its tick to suit the bus: 1.25 µs for this
recording, 0.625 µs for the fastest clock that the datasheet allows (tried on an artificial one, not kept here).

## What went wrong, and what the documents should have said

1. **Attempt 1 failed on my list of expected texts; the wires were right.** `formats.txt` has an example of each
   text, but not where it comes in a message, or how often, and I guessed wrong. One complete message there would
   have saved the attempt. I took the places from the judge's printout; the values still come from the payload alone.
2. **A broken program can make the test wait forever.** `judge.py` has no time limit, and should say that a test
   needs its own (`timeout_time` in cocotb).
3. **`isa.execctrl()` sets WRAP_TOP to 31 if you don't**, and `load()` ORs that with the program's own value: pass
   `wrap_top=0`. No document says so. The `listen` example works without it only because unused memory is `JMP 0`.
4. **`next` can't be a label.** The assembler keeps some words for itself, and only its source lists them.
5. **The datasheet was hard to get**, because many sites refuse automated readers. Its read figure (page 23) calls
   the last bit D8, where the text makes it D7. I followed the text.
6. **My first listener missed a bit at the fastest clock.** A test at that speed showed it.

## Opened outside this repository

- **Read:** the [datasheet](https://www.qdatasheet.com/pdf-view/SDA2506-5-Siemens.pdf) (06.94, pages 15 to 24, SHA-256
  `25808f72e09450e12df738c55a9cecafaa15b319a4ea82f91612fcf7535546a0`).
  <https://datasheetq.com/pdf-view/SDA2506-5-Siemens.pdf> redirects to it.
- **On this computer:** what `sigrok-cli --show -P sda2506` prints; the arguments of cocotb's triggers; this
  session's own log, to make this list.
- **Ten web searches.** Two of the answers retold parts of the datasheet.
- **Tried in vain**, with Claude Code's page reader:
  - refused (403): <https://manualmachine.com/siemens/sda25065/4314083-datasheet>,
    <https://www.alldatasheet.com/html-pdf/45594/SIEMENS/SDA2506-5/248/1/SDA2506-5.html>,
    <https://www.alldatasheet.com/html-pdf/45594/SIEMENS/SDA2506-5/2272/9/SDA2506-5.html>,
    <https://datasheet.eeworld.com.cn/view/683372.html>, <https://datasheet.eeworld.com.cn/view/683343.html>,
    <https://www.datasheets.com/infineon/sde2506>, <https://radiomuseum.org/tubes/tube_sda2506.html>,
    <https://alltransistors.com/any-datasheet.php?doc=sda2506-5&dire=16>
  - not there (404):
    <https://kuiper.mirrorservice.org/sites/www.bitsavers.org/components/siemens/1988_Siemens_Linear_and_Digital_Integrated_Circuits.pdf>
  - too big for the reader:
    <https://bitsavers.trailing-edge.com/components/siemens/1987_Siemens_Consumer_IC_Data_Book.pdf>,
    <https://bitsavers.trailing-edge.com/components/siemens/1988_Siemens_Linear_and_Digital_Integrated_Circuits.pdf>
  - no connection: <https://pdf.ic37.com/INFINEON/SDA2506_datasheet_708038/SDA2506_1.html> to `_10.html`,
    <http://www.stockschlaeger-electronic.de/download/SDA2506.pdf>,
    <https://www.datasheet.hk/iol/datasheet/sda2506-5_279211.pdf>
- **Tried only from the shell**, which has no network:
  <https://zagroselec.ir/STFiles/GetAppDocument/1/True/88ab140b-f0a7-4d46-b6f4-c356d3793749.pdf>,
  <https://www.chipfind.net/datasheet/siemens/sda25065.htm>

I met no decoder source, sigrok test, other result or PIO program for this protocol.
