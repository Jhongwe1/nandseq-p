/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The host side of the chip's SPI port, for a microcontroller or a simulation: registers, program
 * memory, FIFOs and forced instructions (docs/info.md). It knows four wires, the reset and the
 * passing of time, and nothing about what is behind them. The frames are sw/nandseq/host.py's.
 */
#ifndef COSIM_HOST_H
#define COSIM_HOST_H

#include <stddef.h>
#include <stdint.h>

enum host_pin {
	HOST_SCK = 1 << 0,
	HOST_MOSI = 1 << 1,
	HOST_CS_N = 1 << 2,
	HOST_RST_N = 1 << 3,
};

/* What the host stands on. */
struct host_port {
	void *ctx;
	void (*drive)(void *ctx, unsigned pins);	/* the levels of all four outputs */
	int (*miso)(void *ctx);
	void (*wait)(void *ctx, uint32_t cycles);	/* of the chip's clock */
};

/* SCK's half period in chip clock cycles. The chip needs at least 2 for a frame that only writes and
 * 4 for one that reads MISO (docs/info.md). */
#define HOST_WRITE_HALF	2
#define HOST_READ_HALF	4

struct host {
	const struct host_port *port;
	uint32_t write_half, read_half;
	int sample_late;
	unsigned pins;
};

/* Reads twice as fast as docs/info.md allows. MISO moves 3 cycles after SCK falls. That page has the
 * host sample as SCK rises, so half a period must be longer than 3. A host that samples as SCK falls
 * again has a whole period, and then 2 is enough, as for writes. */
void host_read_fast(struct host *h);

/* Registers (docs/isa.md 10.1) */
enum host_reg {
	REG_CTRL = 0,
	REG_FDEBUG = 2,
	REG_IRQ = 12,
	REG_SM0_CLKDIV = 50,		/* then EXECCTRL and SHIFTCTRL */
	REG_SM0_PINCTRL = 55,
	REG_SM1_CLKDIV = 56,		/* the same for lane 1 */
	REG_SM1_ADDR = 59,		/* the instruction it is at */
	REG_SM1_PINCTRL = 61,
	REG_ID = 0x80,
	REG_NSDEBUG = 0x81,
	REG_TS = 0x83,
	REG_NSCTRL = 0x84,
	REG_TRIG_CTRL = 0x85,		/* then TRIG_DELAY */
	REG_TRIG_WIDTH = 0x87,
	REG_MATCH_CTRL = 0x88,
	REG_LANE0_X = 0x90,
	REG_DP_INFO = 0xB0,		/* the words of the chip's own memory */
	REG_SCRIPT_CTRL = 0xB1,
	REG_TRACE = 0xBE,
	REG_DP_STATUS = 0xBF,
};

/* In the status byte: lane 0's RX FIFO has a word */
#define HOST_RX_READY	0x10

/* Starts with the port idle and the chip held in reset for a few cycles. */
void host_init(struct host *h, const struct host_port *port);
void host_wait(struct host *h, uint32_t cycles);

/* A frame, byte by byte: CS_N low, bytes with what MISO sent back, CS_N high. */
void host_begin(struct host *h);
uint8_t host_byte(struct host *h, uint8_t out, uint32_t half);
void host_end(struct host *h);

void host_load(struct host *h, uint8_t at, const uint16_t *words, size_t n);	/* instructions, from address `at` on */
void host_write_regs(struct host *h, uint8_t index, const uint32_t *values, size_t n);
void host_write_reg(struct host *h, uint8_t index, uint32_t value);
uint32_t host_read_reg(struct host *h, uint8_t index);

/* Is there a chip that this library knows? Its ID is "NS" and the version of its ISA (docs/isa.md 10.1): 1.2, or 2.0, which
 * is 1.2 and the data plane. */
int host_finds_chip(struct host *h);
uint8_t host_status(struct host *h);
void host_force(struct host *h, uint8_t lane, uint16_t instruction);

/* TX FIFO: a frame of words, begun and ended by the caller, so that it can be made on the way. */
void host_push_begin(struct host *h, uint8_t lane);
void host_push_word(struct host *h, uint32_t word);

/* RX FIFO: the same. The word is popped after its last byte. */
void host_pop_begin(struct host *h, uint8_t lane);
uint32_t host_pop_word(struct host *h);

/* The chip's own memory, BUF, in words of 32 bits (docs/isa.md 14.1). */
void host_buf_write(struct host *h, uint16_t at, const uint32_t *words, size_t n);
void host_buf_read(struct host *h, uint16_t at, uint32_t *words, size_t n);

/* Starts the script at that word of it (14.4). From then on the chip runs without the host; host_script_runs says whether
 * it still does. */
void host_script_go(struct host *h, uint16_t at);
int host_script_runs(struct host *h);

#endif /* COSIM_HOST_H */
