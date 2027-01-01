# The chip on an FPGA

The RTL of `src/`, as it is, in an FPGA. [acorn.md](acorn.md) is the page to read: the boards, what counts, and what came out.

```
serial port ─► text_host.v ─► SPI port ┐
                   ▲                   src/project.v ─► its pins: inside the FPGA
               self_test.v             (not changed)
```

| File | What it is |
|---|---|
| [top.v](top.v) | the chip and what a board has to add. It also knows boards with sockets for a flash; the Acorn has none |
| [text_host.v](text_host.v) | the host: frames as text over a serial port |
| [self_test.v](self_test.v) | after a reset the board tests the chip by itself, and lights LED 0 |
| [sram.v](sram.v) | block RAM behind the name of the SRAM macro. `test/sram_equal.sby` proves that it does the same |
| [boards/](boards/) | the clock, the pins, and how the bitstream is made |
| [experiments.py](experiments.py), [play.py](play.py), [port.py](port.py) | questions for a board, the program next to the board, and the verdict |
| [board.py](board.py) | random experiments on a board that is on your own desk |
| [sta.py](sta.py) | the longest path, from the delays that nextpnr writes |
| [test/](test/) | all of it in simulation |
