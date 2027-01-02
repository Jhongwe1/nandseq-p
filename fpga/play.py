#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""play.py questions.txt answers.txt [--port /dev/ttyAMA0]: the board's end of experiments.py. It asks the chip, writes down what it says, and does not know what
would be right. With port.py it is all that a computer next to a board needs: Python and nothing else.

A question is a line: its name, how long the script may run in ms, and the 1,024 words of BUF. For each one the chip is reset, BUF is written and read back, and only
if it is the same the script starts. At the end TRACE is read two times. A character that gets lost on the wire makes an answer too short or BUF another one.
Then the question is asked again, from the reset on, at most 20 times. How often is in the answer: its name, the tries, TRACE.

Nobody reads back the reset and GO, so there are other signs. The chip's clock TS counts from the reset on: if it is not near 0 then, there was none. TRACE is 0 after a
reset and 1 when a script starts: if it still is at the end, no script has run. And GO has to come soon after the reset, as test/one_answer.py has tried no later start of
the clock. If one of them is not as it should be, the question is asked again, too. What the TRACE of a script is, plays no part in it. test/wire.py tries all that.

Behind the words there may be a letter of text_host.v, who gets the chip's pins (O if there is none), and then an address in BUF and a number: so many words from there
are in the answer, too."""
import argparse
import sys
import time

from port import FAST, SLOW, Port

# Frames of docs/info.md: how many words BUF has, BUF from word 0 on (write, read), GO, is the script still at work, TRACE, the clock TS
SIZE, WRITE, READ, GO, BUSY, TRACE, TS = "07b000000000", "090000", "0a000000", "03b100010000", "07b100000000", "07be00000000", "078300000000"
RUN = 0x00010000                            # the bit of SCRIPT_CTRL that says so
NO_SCRIPT = "00000000", "00000001"          # TRACE after a reset, and if a script has not run for one clock cycle
SLACK = 3_900_000                           # clock cycles, 0.1 s: so much longer than the wire needs the computer may take from the reset to GO


class Lost(Exception):
    """The wire has not brought everything"""


def ask(port, line):
    try:
        answer = port.exchange(line + "\n", 1, port.patience * (0.3 + len(line) * 30 / port.baud)).strip()
    except TimeoutError:
        raise Lost from None
    if len(answer) != len(line) or not set(answer) <= set("0123456789abcdef"):
        raise Lost
    return answer


def last(answer):
    return int(answer[-8:], 16)


def calm(port):
    """Ends a line that is still open, and forgets what comes"""
    port.exchange("\n", 0)
    time.sleep(0.03 * port.patience)
    port.drop()


def find(port, faster):
    """After a reset the board is slow, and after X it is fast. Who was here before may have said X"""
    for baud in (port.slow, port.fast):
        port.rate(baud)
        port.baud = baud
        calm(port)
        try:
            if last(ask(port, SIZE)) == 1024:
                break
        except Lost:
            pass
    else:
        sys.exit("no chip answers. Is the bitstream in the FPGA?")
    if port.baud == port.slow and faster:
        port.exchange("OX", 0)
        time.sleep(0.05 * port.patience)
        port.rate(port.fast)
        port.baud = port.fast
        calm(port)


def question(port, image, ms, who="O", address=0, count=0):
    begin = time.monotonic()
    port.exchange("OR" + who + "\n", 0)      # first nobody has the pins. So a flash inside the FPGA is a new one each time
    time.sleep(0.001 * port.patience)
    if not 0 < last(ask(port, TS)) < 4_000_000:                 # without a reset it would have counted all of the last question, too
        raise Lost
    ask(port, WRITE + image)
    if ask(port, READ + "0" * len(image))[len(READ):] != image:
        raise Lost
    ask(port, GO)
    if time.monotonic() - begin > port.patience * (port.slack + 20 * len(image) / port.baud):        # ten bits for a character, and the image goes there and comes back
        raise Lost
    end = time.monotonic() + port.patience * (ms / 1000 + 0.05)
    while last(ask(port, BUSY)) & RUN:
        if time.monotonic() > end:
            return "busy"
        time.sleep(ms / 20000)
    look = [TRACE] + [f"0a{int(address):04x}00" + "0" * 8 * int(count)] * bool(int(count))
    one, two = ([ask(port, line) for line in look] for _ in range(2))
    if one != two or one[0][-8:] in NO_SCRIPT:
        raise Lost
    return " ".join([one[0][-8:], *(words[len(READ):] for words in one[1:])])


def options(p):
    p.add_argument("--port", default="/dev/ttyAMA0")
    p.add_argument("--patience", type=float, default=1, help="how much slower than a real board it is, if it is a simulated one")
    p.add_argument("--slow", action="store_true", help="stays at the first rate of the serial port, 115,200 baud. For wires that lose too much at 1,000,000. A question "
                                                        "then takes three seconds")
    p.add_argument("--mhz", type=float, default=40, help="the clock of the FPGA, if it is another one. The two rates of the serial port go with it")
    return p


def ready(a):
    """The port, as the options want it"""
    port = Port(a.port)
    port.patience = a.patience * max(1, 40 / a.mhz)         # the times in the questions are for 40 MHz
    port.slack = SLACK / (a.mhz * 1e6)
    port.slow, port.fast = (SLOW, FAST) if a.mhz == 40 else (round(a.mhz * 1e6 / cycles) for cycles in (347, 40))      # text_host.v: clock cycles for a bit
    return port


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("questions")
    p.add_argument("answers")
    a = options(p).parse_args()
    port = ready(a)
    find(port, not a.slow)
    begin, n, again = time.monotonic(), 0, 0
    with open(a.questions) as questions, open(a.answers, "w") as answers:
        for line in questions:
            name, ms, image, *more = line.split()
            for tries in range(1, 21):
                try:
                    said = question(port, image, float(ms), *more)
                    break
                except Lost:
                    said, again = "lost", again + 1
                    calm(port)
            print(name, tries, said, file=answers, flush=True)
            n += 1
            if n % 100 == 0:
                print(f"{n} questions, {again} asked again, {time.monotonic() - begin:.0f} s", flush=True)
    port.exchange("OR", 0)
    print(f"{n} questions, {again} asked again, {time.monotonic() - begin:.0f} s: done")


if __name__ == "__main__":
    main()
