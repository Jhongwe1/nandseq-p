/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The host side of the SPI port. See host.h; the protocol is in docs/info.md.
 */
#include "host.h"

enum spi_command {
	CMD_WRITE_IMEM = 0x01,
	CMD_WRITE_REG = 0x03,
	CMD_READ_STATUS = 0x04,
	CMD_TXF_PUSH32 = 0x05,
	CMD_RXF_POP32 = 0x06,
	CMD_READ_REG = 0x07,
	CMD_FORCE = 0x08,
	CMD_BUF_WRITE = 0x09,
	CMD_BUF_READ = 0x0A,
};

/* Chip clock cycles around CS_N: the synchronizer takes 2, and the frame starts on the 3rd */
#define CS_GAP		4
#define RESET_CYCLES	10

static void drive(struct host *h, unsigned pins)
{
	h->pins = pins;
	h->port->drive(h->port->ctx, pins);
}

void host_wait(struct host *h, uint32_t cycles)
{
	h->port->wait(h->port->ctx, cycles);
}

void host_init(struct host *h, const struct host_port *port)
{
	h->port = port;
	h->write_half = HOST_WRITE_HALF;
	h->read_half = HOST_READ_HALF;
	h->sample_late = 0;
	drive(h, HOST_CS_N);
	host_wait(h, RESET_CYCLES);
	drive(h, HOST_CS_N | HOST_RST_N);
	host_wait(h, 2);		/* the chip leaves reset on the second edge (docs/isa.md 10.2) */
}

void host_read_fast(struct host *h)
{
	h->read_half = HOST_WRITE_HALF;
	h->sample_late = 1;
}

/* ------------------------------------------------------------------ frames */

void host_begin(struct host *h)
{
	drive(h, h->pins & ~(unsigned)HOST_CS_N);
	host_wait(h, CS_GAP);
}

/* SPI mode 0, most significant bit first: MOSI changes as SCK falls and both sides sample as it rises,
 * or the host half a period later. */
uint8_t host_byte(struct host *h, uint8_t out, uint32_t half)
{
	unsigned idle = h->pins & ~(unsigned)(HOST_SCK | HOST_MOSI);
	uint8_t in = 0;
	int k;

	for (k = 7; k >= 0; k--) {
		unsigned pins = idle | (out >> k & 1 ? HOST_MOSI : 0);

		drive(h, pins);
		host_wait(h, half);
		if (!h->sample_late)
			in = (uint8_t)(in << 1 | h->port->miso(h->port->ctx));
		drive(h, pins | HOST_SCK);
		host_wait(h, half);
		if (h->sample_late)
			in = (uint8_t)(in << 1 | h->port->miso(h->port->ctx));
	}
	drive(h, h->pins & ~(unsigned)HOST_SCK);
	return in;
}

void host_end(struct host *h)
{
	host_wait(h, CS_GAP);
	drive(h, h->pins | HOST_CS_N);
	host_wait(h, CS_GAP);
}

static void put(struct host *h, uint8_t byte)
{
	host_byte(h, byte, h->write_half);
}

static void put32(struct host *h, uint32_t v)
{
	put(h, (uint8_t)(v >> 24));
	put(h, (uint8_t)(v >> 16));
	put(h, (uint8_t)(v >> 8));
	put(h, (uint8_t)v);
}

static uint32_t get32(struct host *h)
{
	uint32_t v = 0;
	int i;

	for (i = 0; i < 4; i++)
		v = v << 8 | host_byte(h, 0, h->read_half);
	return v;
}

void host_load(struct host *h, uint8_t at, const uint16_t *words, size_t n)
{
	size_t i;

	host_begin(h);
	put(h, CMD_WRITE_IMEM);
	put(h, at);
	for (i = 0; i < n; i++) {
		put(h, (uint8_t)(words[i] >> 8));
		put(h, (uint8_t)words[i]);
	}
	host_end(h);
}

void host_write_regs(struct host *h, uint8_t index, const uint32_t *values, size_t n)
{
	size_t i;

	host_begin(h);
	put(h, CMD_WRITE_REG);
	put(h, index);
	for (i = 0; i < n; i++)
		put32(h, values[i]);
	host_end(h);
}

void host_write_reg(struct host *h, uint8_t index, uint32_t value)
{
	host_write_regs(h, index, &value, 1);
}

uint32_t host_read_reg(struct host *h, uint8_t index)
{
	uint32_t v;

	host_begin(h);
	host_byte(h, CMD_READ_REG, h->read_half);
	host_byte(h, index, h->read_half);
	v = get32(h);
	host_end(h);
	return v;
}

int host_finds_chip(struct host *h)
{
	uint32_t id = host_read_reg(h, REG_ID);

	return id == 0x4E530102 || id == 0x4E530200;
}

uint8_t host_status(struct host *h)
{
	uint8_t st;

	host_begin(h);
	st = host_byte(h, CMD_READ_STATUS, h->read_half);
	host_end(h);
	return st;
}

void host_force(struct host *h, uint8_t lane, uint16_t instruction)
{
	host_begin(h);
	put(h, CMD_FORCE);
	put(h, lane);
	put(h, (uint8_t)(instruction >> 8));
	put(h, (uint8_t)instruction);
	host_end(h);
}

void host_push_begin(struct host *h, uint8_t lane)
{
	host_begin(h);
	put(h, CMD_TXF_PUSH32);
	put(h, lane);
}

void host_push_word(struct host *h, uint32_t word)
{
	put32(h, word);
}

void host_pop_begin(struct host *h, uint8_t lane)
{
	host_begin(h);
	host_byte(h, CMD_RXF_POP32, h->read_half);
	host_byte(h, lane, h->read_half);
}

uint32_t host_pop_word(struct host *h)
{
	return get32(h);
}

void host_buf_write(struct host *h, uint16_t at, const uint32_t *words, size_t n)
{
	size_t i;

	host_begin(h);
	put(h, CMD_BUF_WRITE);
	put(h, (uint8_t)(at >> 8));
	put(h, (uint8_t)at);
	for (i = 0; i < n; i++)
		put32(h, words[i]);
	host_end(h);
}

void host_buf_read(struct host *h, uint16_t at, uint32_t *words, size_t n)
{
	size_t i;

	host_begin(h);
	host_byte(h, CMD_BUF_READ, h->read_half);
	host_byte(h, (uint8_t)(at >> 8), h->read_half);
	host_byte(h, (uint8_t)at, h->read_half);
	host_byte(h, 0, h->read_half);		/* the memory takes its time */
	for (i = 0; i < n; i++)
		words[i] = get32(h);
	host_end(h);
}

#define SCRIPT_GO	(1u << 16)		/* and read back, it says that the script runs */

void host_script_go(struct host *h, uint16_t at)
{
	host_write_reg(h, REG_SCRIPT_CTRL, SCRIPT_GO | at);
}

int host_script_runs(struct host *h)
{
	return !!(host_read_reg(h, REG_SCRIPT_CTRL) & SCRIPT_GO);
}
