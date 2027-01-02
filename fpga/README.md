# The chip on an FPGA

The RTL of `src/`, as it is, in an FPGA. Two pages say what counts on a board, and what came out:

- [acorn.md](acorn.md): is the chip in the FPGA the same as in simulation, on every clock cycle?
- [nand/README.md](nand/README.md): next to a NAND flash in the same FPGA, it cuts the power a million times.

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
| [nand/](nand/) | a NAND flash that loses its power, as logic. With it, the experiments, their answers, and the comparison with a model in C ([cosim/](../cosim/README.md)) |
| [boards/](boards/) | the clock, the pins, how the bitstreams are made, and their SHA-256 |
| [zero.py](zero.py) | question zero: is the bitstream what it should be? |
| [experiments.py](experiments.py), [play.py](play.py), [port.py](port.py) | questions for a board, the program next to the board, and the verdict |
| [results/](results/) | what each board has said, and what is right |
| [board.py](board.py) | random experiments on a board that is on your own desk |
| [sta.py](sta.py) | the longest path, from the delays that nextpnr writes |
| [test/](test/) | all of it in simulation, planted mistakes (would a board with a wrong chip be found out?), a proof that the questions have only one right answer, and a look into the finished bitstream |
