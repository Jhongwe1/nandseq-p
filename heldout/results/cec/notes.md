# HDMI-CEC: PASS, attempt 1 of 10

CEC is the single wire in an HDMI cable over which a TV and its devices send each other short commands, such
as "go to standby". Here the chip is the sender. sigrok's decoder reported exactly what was sent (448 items,
and 418 with the judge's other data), without a warning.

The chip has four small processors, called lanes, that run programs for its pins with exact timing, like
the PIO of a Raspberry Pi RP2040. The host, a computer, loads a program and exchanges data with it through
short queues (FIFOs).

## The message

One message is a CEC frame: a start bit, then 1 to 16 blocks of 10 bits. A block is 8 information bits,
EOM (1 in the last block) and ACK. The first block has the addresses of sender and receiver, 4 bits each;
15 means everybody. The second is the command, the rest are its operands. A first block alone only asks if
a device is there. Devices pull the wire low, and a resistor pulls it up again:

| | low | until the wire falls again |
|---|---|---|
| start bit | 3.7 ms | 4.5 ms |
| 0 | 1.5 ms | 2.4 ms |
| 1 | 0.6 ms | 2.4 ms |

The sender sends ACK as a 1, and the receiver turns it into a 0 to accept the block. In a message to
everybody, a 0 refuses it instead.

## Who did what

- **The host** sent the information bits and EOM of each block, then zeros up to a whole byte: 16 bits for a
  message of one block, 144 for 16 blocks. It computed nothing. CEC has no checksum.
- **The chip** did the rest with one lane, 30 instructions and one pin. It waits until the wire has been free
  for 7 bit times, makes the start bit and all the timing, and reads ACK. When a block is refused or another
  device talks over it, it stops and drops the rest. One word tells the host if the message got through.
- **The test bench** was every other device. It checked each edge against the specification's limits, and
  accepted or refused blocks. Addresses, commands, operands and refusals come from the payload, within the
  specification's tables (`messages.py`).

The 64 messages put 160 blocks on the wire; 12 were refused, 7 of them before their last block. The clock
was 100 kHz (CLKDIV 10), for a short simulation. At 40 MHz CLKDIV is 4000, which I tried with one message.
In a second test, not recorded, the chip waits for a TV that is talking, loses when both start at once, and
gets through on its second try.

## What it does not do

- Repeat a lost message. The specification wants at least one retry: the host has to send it again, and the
  test does not.
- Listen. `listen.pio` (one lane, 11 instructions) hears the recording and hands the host the same blocks,
  but it never acknowledges, and the two programs need 41 words where the chip has 32.

The judge's data had no refused message to everybody, so sigrok has not seen that case. The bench checked it
with other data.

## What went wrong, and what the documents should have said

- The assembler refuses the labels `block`, `next` and `zero` with "unknown instruction": they are reserved
  words. `docs/isa.md` should list them.
- `isa.execctrl()` sets WRAP_TOP to 31, and `load_frames` ORs that with the program's `.wrap`, so the lane
  runs on past it. I saw this in the source and passed `wrap_top=0`. The docstring should warn of it.
- sigrok's help text swaps the descriptions of `eom-0` and `eom-1`. `formats.txt` is right and could say so.
  It could also say that `ACK` means "accepted", even where the bit is a 1.
- Rule 5 allows one FIFO bit per bit time, and the program keeps to that while it sends. But the host fed
  2,056 bits for 1,600 on the wire: 252 belong to blocks dropped after a refusal, and 364 are the zeros that
  fill a byte. The rule should say how to count those.
- My first data had a language code that does not exist; I corrected that before the attempt. The codes are
  from memory, and I could compare them with Wikipedia's only up to about `tel`.

## What I opened outside this repository

- [HDMI Specification 1.3a](https://opis-cdn.tinkoffjournal.ru/mercury/best-audio-connection-1.xga2vawi7dfs..pdf), Supplement 1: the source for everything here
- Wikipedia: [Consumer Electronics Control](https://en.wikipedia.org/wiki/Consumer_Electronics_Control), [List of ISO 639-2 codes](https://en.wikipedia.org/wiki/List_of_ISO_639-2_codes)
- Tried without success: the specification at [MIT](https://fpga.mit.edu/6205/_static/F24/default_files/CEC_HDMI_Specification.pdf), the [US patent office](https://ptacts.uspto.gov/ptacts/public-informations/petitions/1557937/download-documents?artifactId=R0FPUB3uQTTDyi_CTuBDRJpESg4npanjeHp1PE2phSsYZpD2GLaudo8) and the [Internet Archive](https://web.archive.org/web/20171009194844/http://www.microprocessor.org/HDMISpecification13a.pdf); [language codes](https://www.loc.gov/standards/iso639-2/ISO-639-2_utf-8.txt) at the Library of Congress
- Web searches for the specification. The results named a CEC driver on GitHub, which I did not open.
- On this computer: `sigrok-cli --version` and `--show -P cec`, and the session's `env.sh`

I met no source of the decoder, no sigrok test and no PIO program for CEC.
