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
| `i2c.pio` | I2C controller with clock stretching, NAK detection, and START/STOP from an instruction table (`i2c`, `set_scl_sda`). Needs the output enables of SDA and SCL inverted, as the RP2040 does in its GPIO block: `PAD_OEINV` here | `test/test.py::test_i2c_*` |

NANDseq-P's own program, which needs the storage extensions (docs/isa.md section 9):

| File | Protocol | Test |
|---|---|---|
| `onfi.pio` | ONFI NAND flash, asynchronous interface, timing mode 0 at 40 MHz: command, address, data in and out, and a wait on R/B# that measures the busy time with the timestamp and gives up after a budget. The header lists every ONFI timing it meets and by how much | `test/test_onfi.py`, `sw/tests/test_onfi_program.py` |

Assemble with `python3 -m nandseq.asm <file>` (from `sw/`).
