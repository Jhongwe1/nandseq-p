# A NAND flash in C

[The flash inside the FPGA](../fpga/nand/README.md) is compared with this one on every clock cycle. It comes from the co-simulations of this project. The rest of them will be in
this folder with the next release.

| File | What it is |
|---|---|
| [onfi.h](onfi.h), [onfi.c](onfi.c) | the flash at its pins, as in ONFI 2.2: 8 bits, asynchronous. Every time that the host must keep is checked on every edge |
| [array.h](array.h), [array.c](array.c), [geometry.h](geometry.h) | its pages and blocks, and what a power cut leaves in them |
| [host.h](host.h), [host.c](host.c) | the other side of the chip's SPI port: registers, memory, programs |
| [keel/](keel/) | the store of the pages, and a generator of random numbers, from another repository of the same author ([ORIGIN](keel/ORIGIN)) |

## What a power cut meets

If the power goes inside a program or inside an erase, each bit that has to change has its own moment, spread evenly over the time that the operation takes. At the cut it has changed or not.
**That is an assumption and not a measurement.** No maker of flash says which bits have changed at which moment.
