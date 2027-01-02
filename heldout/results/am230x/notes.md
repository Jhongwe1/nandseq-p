# am230x: the chip plays a humidity and temperature sensor

**PASS, at attempt 1 of 10** (1 January 2027, [attempts.jsonl](attempts.jsonl)). The host did no coding, so it is
a full pass.

**The protocol.** The AM2302, also sold as DHT22, is a sensor with one signal wire, SDA. A resistor pulls the
wire high, and either side can pull it low. A microcontroller asks for a reading: it holds the wire low for 1 ms
and lets go. The sensor answers with 80 µs low, 80 µs high, 40 bits, and 50 µs low as the end. Every bit is 50 µs
low and then high: 26 µs for a 0, 70 µs for a 1.

**One message** is one reading, from the question to the end; 16 were sent. Its 40 bits, highest bit first:

| Field | Bits | What it holds | Where it comes from |
|---|---|---|---|
| humidity | 16 | percent × 10: 0 to 999 | payload |
| temperature | 16 | °C × 10, bit 15 set below zero: −40.0 to 80.0 | payload |
| check byte | 8 | the sum of the four bytes before it, lowest 8 bits | the host computes it |

The manual (tables 2 and 3) does not allow most 16-bit numbers here, so a field takes the next two bytes of the
payload until it does. That leaves about 20 random bits in a reading, 323 in all.

## Who did what

- **The chip is the sensor** ([am230x.pio](am230x.pio)). It recognises the start signal (a low of 0.7 ms gets no
  answer), waits, responds, turns bits into pulses and ends the message. It uses lane 0 of 4, 24 of the 32
  instructions, pin `uio[0]`, and the 40 MHz clock divided by 80, so a step of the program is 2 µs.
- **The host** sent 40 bits for each message, the three fields, before the microcontroller asked. It computed
  the check byte, and wrote nothing else to the chip while recording.
- **The test bench is the microcontroller.** It makes the start signal, 2 of the 86 level changes of a message. It
  also measures the answer, so [the test](test_am230x.py) checks the bits and these times before sigrok does:

| µs | start signal (bench) | wait | response low, high | bit low | 0 high | 1 high | end low |
|---|---|---|---|---|---|---|---|
| manual, table 6 | 800–20,000 | 25–45 | 75–85 each | 48–55 | 22–30 | 68–75 | 45–55 |
| recorded | 1,000 | 31–32 | 80 each | 50 | 26 | 70 | 50 |

**One rule of the manual is not kept:** readings should be 2 s apart, because the sensor needs that time to
measure. The bench asks again after 1 ms: 2 s are 80 million clock cycles to simulate. The chip itself does not
need the pause, because its next reading comes from the host.

**The other direction** (not counted). [listen.pio](listen.pio), 15 instructions on one lane, hears the recorded
wire and hands the host the 5 bytes of each reading. All 16 were right. From a copy of the first reading with one
bit changed, it heard that bit changed, and the check byte no longer fitted.

## What went wrong, and what the documents should have said

Nothing went wrong on the chip: the first program that assembled ran as planned. Around it:

- **`isa.execctrl()` loses a program's wrap.** Its `WRAP_TOP` is 31 by default, and `load_frames()` in
  `sw/nandseq/host.py` ORs that into the program's own. So `uart_rx` wraps at 31, not 8, in `test_uart_rx` and in
  the `listen` control, and works only because empty memory is `jmp 0`. The docstring of `load_frames` should
  say: pass `wrap_top=0`, as the I2C test does.
- **Reserved words.** A label can't be called `next`: the word belongs to `irq next`. `docs/isa.md` has no list.
- **Time.** At 40 MHz a run takes 4 minutes (about 17,000 clock cycles a second) and an attempt 9. `prompt.md`
  should say so: a session that stops its commands after 10 minutes could lose an attempt.

## Opened outside this repository

- [AM2302 manual v1.1](https://atta.szlcsc.com/upload/public/pdf/source/20161123/1479873083101.pdf) by Aosong, in
  Chinese: the source of all numbers above.
- [AM2302](https://cdn-shop.adafruit.com/datasheets/Digital+humidity+and+temperature+sensor+AM2302.pdf) and
  [DHT22](https://cdn.sparkfun.com/assets/f/7/d/9/c/DHT22.pdf) datasheets by Aosong, in English, without
  tolerances. They want a start signal of 1 ms or more and a wait of 20–40 µs; the recording fits that too.
- Two copies that did not open: [eleparts](https://eleparts.co.kr/data/goods_attach/201809/good-pdf-6725337-1.pdf)
  (404) and [ofweek](https://enimages.ofweek.com/Uploads/20180525/5b078b2766a59.pdf) (503).
- The results of two web searches for these documents; `sigrok-cli --version` and `--show -P am230x`; and `env.sh`
  next to this clone, which only sets the temporary folder.

I opened no decoder source, no sigrok test, no other session's folder and no PIO program for this protocol, and
met none by accident. Two details of the decoder's text were guesses that attempt 1 confirmed: lower-case
hexadecimal, and a `Byte` line for the check byte too. They may come from my training data, as the trial's
[README](../../README.md) warns.
