# The prompt

Every drawn protocol gets one new Claude Code session (Claude Opus 5.6). It starts in a fresh clone of
this repository, at the commit that adds the draw's result. It gets the text below the line, with
`DECODER` replaced by the drawn name, and nothing else. If a session breaks off, a new one gets the
same text and the folder as it was left.

---

Make the NANDseq-P chip send one protocol: the one that sigrok's decoder `DECODER` reads. The rules in
heldout/README.md bind you. Work alone, in heldout/results/DECODER/, and change nothing outside it.

Read first: README.md, docs/isa.md, docs/info.md, programs/ and test/test.py; in heldout/ the files
README.md, harness.py, tb.v, judge.py, Makefile and controls/test_controls.py, which holds finished
examples; the lines about `DECODER` in heldout/pool.csv and heldout/formats.txt; and the output of
`sigrok-cli --show -P DECODER`. Then find the protocol's public specification, and read it.

Write these files:

- `DECODER.pio`: your program or programs.
- `test_DECODER.py`: a cocotb test like the examples. It takes its data from
  `payload(RANDOMNESS, "DECODER", n)`, runs the chip, plays the other device if the protocol has one,
  records the pins, and writes plan.json and expected.txt.
- `notes.md`: for a reader who knows neither the protocol nor the chip, one page.

The message is the smallest complete unit of the protocol: a frame, a packet, a word, a step. Send at
least 16, and at least 64 random bits from the chip. Fill every field that the specification leaves open
from the payload, in the order in which the bits go on the wire. A field of n bits takes the next
ceil(n / 8) bytes, big-endian, and keeps the lowest n bits; if the specification does not allow that
value, take the next bytes. Compute expected.txt from the payload, never from what the decoder said; the
order of its lines is explained in judge.py.

`make -C heldout run P=DECODER` simulates, as often as you like. It needs Icarus Verilog and the
packages of test/requirements.txt. `python3 heldout/judge.py heldout/results/DECODER` is one of your ten
attempts. Only the judge and the `--show` above need sigrok: sigrok-cli 0.7.2 with libsigrokdecode 0.5.3,
as Ubuntu 26.04 packages them. If they are not in the usual place, the environment variables SIGROK_CLI
(the program) and SIGROKDECODE_DIR (the folder of the decoders) say where; use `$SIGROK_CLI --show` then.
sigrok decodes only in the judge: do not run a decoder in any other way.

Do not read the decoder's source, sigrok's tests, other folders in heldout/results/, or a PIO program for
this protocol. If you meet one by accident, say so in notes.md. Do not ask a person for help.

The host sends the message's fields, checksum included, and nothing more. If the chip can't do the rest,
let the host do as little more as possible and say so: the result is then "pass with host coding".

After a PASS, write `listen.pio` and `test_listen.py`: a program that hears the recorded wires, with
`replay` from harness.py, and hands the host the same message. The example is `listen` in
controls/test_controls.py. It is not counted, so stop if it takes longer than the first part did.

At the end notes.md says: the verdict and the number of attempts; what the message is; what the host sent
for each message, in bits, and what it computed; the lanes, instructions and clock used; every link and
file outside this repository that you opened; what went wrong on the way, and what the documents of
this repository should have said; and if it failed, why.
