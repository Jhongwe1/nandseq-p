# Example programs

These are Raspberry Pi's own PIO programs from
[pico-examples](https://github.com/raspberrypi/pico-examples) (BSD-3-Clause, copyright notice kept in
each file), copied unchanged. They run on NANDseq-P as they are; only the pin numbers in the
configuration change. That is the point: flexibility measured with programs this chip was not
designed for.

| File | Protocol | Test |
|---|---|---|
| `uart_tx.pio` | UART transmit, 8N1 | `test/test.py::test_uart_tx_*` |
| `uart_rx.pio` | UART receive, 8N1, with framing check (`uart_rx`) | `test/test.py::test_uart_rx` |
| `spi.pio` | SPI controller, CPHA 0 and 1 (`spi_cpha0`, `spi_cpha1`) | `test/test.py::test_spi_*` |

Assemble with `python -m nandseq.asm <file>` (from `sw/`). NAND flash (ONFI) programs follow in v1.2.
