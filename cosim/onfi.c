/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * An ONFI NAND flash at its pins. See onfi.h. Section and table numbers are ONFI 2.2's.
 */
#include "onfi.h"

#include <assert.h>
#include <stdlib.h>
#include <string.h>

#define NEVER		UINT64_MAX
#define LONG_AGO	(0 - ((uint64_t)1 << 62))	/* t - LONG_AGO is longer than any limit */

#define PARAM_BYTES	256
#define PARAM_COPIES	3

enum command {
	CMD_NONE = -1,
	CMD_READ = 0x00,
	CMD_COLUMN = 0x05,		/* change read column */
	CMD_PROGRAM_GO = 0x10,
	CMD_READ_GO = 0x30,
	CMD_ERASE = 0x60,
	CMD_STATUS = 0x70,
	CMD_PROGRAM = 0x80,
	CMD_WRITE_COLUMN = 0x85,	/* change write column */
	CMD_READ_ID = 0x90,
	CMD_ERASE_GO = 0xD0,
	CMD_COLUMN_GO = 0xE0,
	CMD_PARAMETERS = 0xEC,
	CMD_RESET = 0xFF,
};

enum status_bit {
	SR_FAIL = 0x01,
	SR_ARDY = 0x20,
	SR_RDY = 0x40,
	SR_WP_N = 0x80,
};

/* What the bus is being used for */
enum phase {
	PH_IDLE = 0,
	PH_ADDRESS,		/* address cycles of `cmd` */
	PH_DATA_IN,		/* a program's data */
	PH_DATA_OUT,		/* bytes of `out` */
	PH_STATUS,
};

enum busy_op {
	BUSY_NOT = 0,
	BUSY_POWER_ON,
	BUSY_RESET,
	BUSY_READ,
	BUSY_PARAMETERS,
	BUSY_ARRAY,		/* a program or an erase: array.c knows which */
};

struct onfi {
	struct onfi_config cfg;
	struct array *array;
	uint32_t page_bytes;

	/* the host's pins now, and when each of these last happened */
	uint64_t now;
	unsigned pins;
	uint8_t dq, dq_oe;
	uint64_t changed;		/* when the pins came to be as they are */
	uint64_t off_at, on_at;		/* the supply: when it last went, and came back; NEVER while it is off */
	int told;			/* about a pin that is high, since it went */
	struct {
		uint64_t cle, ale, dq, dq_release, wp, ce_fall;
		uint64_t we_fall, re_fall;	/* any, also while deselected */
		uint64_t we_cycle, re_cycle;	/* the ones that began a cycle of this NAND */
		uint64_t latch, re_rise;	/* the rises that ended one */
		uint64_t address, column, ready;
	} at;
	int we_ours, re_ours;		/* the strobe is low, in a cycle of this NAND */

	/* commands */
	enum phase phase;
	int needs_reset;		/* since power on */
	int cmd;			/* the first cycle of the command in progress, or CMD_NONE */
	int column_cmd;			/* 05h or 85h while its address cycles come in, or CMD_NONE */
	uint8_t address[5];
	unsigned naddress;
	uint8_t column_address[2];
	unsigned ncolumn;
	uint32_t block, page, column;
	uint8_t fail;
	uint8_t *reg;			/* the page register */
	const uint8_t *out;		/* what data output reads; NULL when there is nothing */
	uint32_t out_len;
	int out_wraps;

	/* busy from..to (R/B#) */
	enum busy_op op;
	uint64_t busy_from, busy_to, confirm;

	/* the read cycle on DQ: driven in [from, until], right in [valid_from, valid_until] */
	int reading;			/* CE# and RE# are low */
	int read_status;		/* and it is the status that is out: it follows the NAND */
	uint8_t byte;
	uint64_t drive_from, drive_until, valid_from, valid_until;
	int conflict;

	uint64_t tightest[ONFI_NHOST];
	uint32_t nviolations;
	struct onfi_violation violation[ONFI_KEPT];
	uint32_t ncuts;
	struct onfi_cut cut;
	uint8_t parameters[PARAM_BYTES * PARAM_COPIES];
};

/* ------------------------------------------------------------------ configuration */

#define US(us)	((uint64_t)(us) * 1000000)	/* in ps */
#define NS(ns)	((uint64_t)(ns) * 1000)

void onfi_config_default(struct onfi_config *cfg)
{
	static const uint16_t mode0_ns[ONFI_NTIMES] = {
#define ONFI_NS(name, ns, what) [ONFI_##name] = ns,
		ONFI_HOST_TIMES(ONFI_NS)
		ONFI_NAND_TIMES(ONFI_NS)
#undef ONFI_NS
	};
	static const uint8_t id[4] = { 0xEC, 0xD3, 0x51, 0x95 };	/* the same as sw/nandseq/onfi.py */
	int i;

	memset(cfg, 0, sizeof(*cfg));
	cfg->array.geo.page_size = 512;
	cfg->array.geo.spare_size = 16;
	cfg->array.geo.pages_per_block = 32;
	cfg->array.geo.blocks = 32;
	for (i = 0; i < ONFI_NTIMES; i++)
		cfg->time[i] = NS(mode0_ns[i]);
	cfg->busy.tR = US(10);
	cfg->busy.tPROG = US(50);
	cfg->busy.tBERS = US(100);
	cfg->busy.tRST = US(5);
	cfg->busy.tPOR = US(2);
	cfg->busy.tWB = NS(110);
	cfg->off_low = NS(200);
	cfg->on_low = US(50);		/* 2.15.1: until then R/B# is undefined */
	memcpy(cfg->id, id, sizeof(id));
}

const char *onfi_name_str(enum onfi_name name)
{
	static const char *const names[ONFI_NNAMES] = {
#define ONFI_STR(name, ns, what) [ONFI_##name] = #name,
		ONFI_HOST_TIMES(ONFI_STR)
		ONFI_NAND_TIMES(ONFI_STR)
#undef ONFI_STR
		[ONFI_PROTOCOL] = "protocol",
		[ONFI_BUS_CONFLICT] = "bus conflict",
		[ONFI_NO_SUPPLY] = "no supply",
		[ONFI_ARRAY] = "array",
	};

	return name < ONFI_NNAMES ? names[name] : "?";
}

uint16_t onfi_crc16(const uint8_t *data, uint32_t len)
{
	uint16_t crc = 0x4F4E;
	uint32_t i;
	int k;

	for (i = 0; i < len; i++) {
		crc ^= (uint16_t)(data[i] << 8);
		for (k = 0; k < 8; k++)
			crc = (uint16_t)(crc & 0x8000 ? crc << 1 ^ 0x8005 : crc << 1);
	}
	return crc;
}

static void put_le(uint8_t *p, uint32_t value, int bytes)
{
	int i;

	for (i = 0; i < bytes; i++)
		p[i] = (uint8_t)(value >> (8 * i));
}

static uint32_t round_up_us(uint64_t ps)
{
	return (uint32_t)((ps + US(1) - 1) / US(1));
}

/* The parameter page (5.7.1, Table 42): every mandatory field of an x8, SDR-only NAND. */
static void build_parameter_page(struct onfi *n)
{
	const struct onfi_config *c = &n->cfg;
	const struct nand_geometry *g = &c->array.geo;
	uint8_t *p = n->parameters;
	uint32_t endurance = c->array.endurance ? c->array.endurance : 100000;
	int i;

	memcpy(p, "ONFI", 4);
	put_le(p + 4, 0x001E, 2);		/* revisions 1.0, 2.0, 2.1, 2.2 */
	put_le(p + 6, 0, 2);			/* features: pages in order, one LUN, x8 */
	put_le(p + 8, 0, 2);			/* no optional command */
	memcpy(p + 32, "NANDSEQ     ", 12);
	memcpy(p + 44, "COSIM NAND MODEL    ", 20);
	p[64] = c->id[0];
	put_le(p + 80, g->page_size, 4);
	put_le(p + 84, g->spare_size, 2);
	put_le(p + 92, g->pages_per_block, 4);
	put_le(p + 96, g->blocks, 4);
	p[100] = 1;				/* LUNs */
	p[101] = (uint8_t)(0x20 | c->row_cycles);	/* 2 column address cycles, and the row's */
	p[102] = 1;				/* bits per cell */
	put_le(p + 103, g->blocks / 50, 2);	/* bad blocks, at most */
	for (; endurance > 255 || (endurance >= 10 && endurance % 10 == 0); endurance /= 10)
		p[106]++;			/* endurance: p[105] x 10^p[106] */
	p[105] = (uint8_t)endurance;
	p[107] = 1;				/* block 0 is good */
	p[110] = (uint8_t)(c->array.programs_per_page ? c->array.programs_per_page : 1);
	p[112] = 1;				/* bits to correct per 512 bytes */
	p[128] = 10;				/* pF */
	put_le(p + 129, 0x0001, 2);		/* timing mode 0 */
	put_le(p + 133, round_up_us(c->busy.tPROG), 2);
	put_le(p + 135, round_up_us(c->busy.tBERS), 2);
	put_le(p + 137, round_up_us(c->busy.tR), 2);
	put_le(p + 139, (uint32_t)(c->time[ONFI_tCCS] / 1000), 2);
	p[150] = 10;				/* pF */
	put_le(p + 254, onfi_crc16(p, 254), 2);
	for (i = 1; i < PARAM_COPIES; i++)
		memcpy(p + i * PARAM_BYTES, p, PARAM_BYTES);
}

/* No supply: nothing is driven or going on, and every edge is long ago. The rest is what a RESET
 * clears, and nothing works before one. */
static void forget(struct onfi *n)
{
	n->at.cle = n->at.ale = n->at.dq = n->at.dq_release = n->at.wp = n->at.ce_fall = LONG_AGO;
	n->at.we_fall = n->at.re_fall = n->at.we_cycle = n->at.re_cycle = LONG_AGO;
	n->at.latch = n->at.re_rise = n->at.address = n->at.column = n->at.ready = LONG_AGO;
	n->we_ours = n->re_ours = 0;
	n->needs_reset = 1;
	n->phase = PH_IDLE;
	n->op = BUSY_NOT;
	n->drive_from = NEVER;
}

struct onfi *onfi_create(const struct onfi_config *cfg)
{
	struct onfi *n = calloc(1, sizeof(*n));
	int i;

	if (!n)
		return NULL;
	n->cfg = *cfg;
	if (!n->cfg.row_cycles)
		n->cfg.row_cycles = 3;
	n->page_bytes = nand_page_bytes(&cfg->array.geo);
	n->array = array_create(&cfg->array);
	n->reg = malloc(n->page_bytes);
	if (!n->array || !n->reg) {
		onfi_destroy(n);
		return NULL;
	}
	build_parameter_page(n);
	for (i = 0; i < ONFI_NHOST; i++)
		n->tightest[i] = NEVER;
	n->on_at = NEVER;		/* off so far */
	forget(n);
	return n;
}

void onfi_destroy(struct onfi *n)
{
	if (!n)
		return;
	array_destroy(n->array);
	free(n->reg);
	free(n);
}

/* ------------------------------------------------------------------ checking */

static void violate(struct onfi *n, uint64_t t, enum onfi_name name, uint64_t took, uint64_t need,
		    const char *what)
{
	struct onfi_violation v = { .t = t, .name = name, .took = took, .need = need, .what = what };

	if (n->nviolations < ONFI_KEPT)
		n->violation[n->nviolations] = v;
	n->nviolations++;
}

static void protocol(struct onfi *n, uint64_t t, const char *what)
{
	violate(n, t, ONFI_PROTOCOL, 0, 0, what);
}

/* At least time[name] must have passed since `since`. */
static void check(struct onfi *n, uint64_t t, uint64_t since, enum onfi_name name)
{
	static const char *const what[ONFI_NHOST] = {
#define ONFI_WHAT(id, ns, text) [ONFI_##id] = text,
		ONFI_HOST_TIMES(ONFI_WHAT)
#undef ONFI_WHAT
	};
	uint64_t took = t - since;

	if (took < n->tightest[name])
		n->tightest[name] = took;
	if (took < n->cfg.time[name])
		violate(n, t, name, took, n->cfg.time[name], what[name]);
}

/* The pins have been as they are since n->changed, until t. Was one of them high while the supply was gone, or not up yet? */
static void check_supply(struct onfi *n, uint64_t t)
{
	uint64_t from = n->off_at + n->cfg.off_low, to = n->on_at == NEVER ? NEVER : n->on_at + n->cfg.on_low;

	if (n->told || !((n->pins & ~(unsigned)ONFI_POWER) || (n->dq & n->dq_oe)))
		return;
	if (from < n->changed)
		from = n->changed;
	if (to > t)
		to = t;
	if (from >= to)
		return;
	n->told = 1;
	violate(n, from, ONFI_NO_SUPPLY, 0, 0, from < n->on_at ? "a pin is high while the supply is off" :
		"a pin is high before the supply is up");
}

static int is_busy(const struct onfi *n, uint64_t t)
{
	return n->op != BUSY_NOT && t >= n->busy_from && t < n->busy_to;
}

static uint8_t status(const struct onfi *n, uint64_t t)
{
	uint8_t sr = n->pins & ONFI_WP_N ? SR_WP_N : 0;
	uint8_t fail = n->fail;

	if (is_busy(n, t))
		return sr;
	if (n->op == BUSY_ARRAY && t >= n->busy_to)	/* over by t, though nobody has settled it */
		fail = array_will_fail(n->array) ? SR_FAIL : 0;
	return (uint8_t)(sr | SR_RDY | SR_ARDY | fail);
}

/* ------------------------------------------------------------------ busy */

static void go_busy(struct onfi *n, uint64_t t, enum busy_op op, uint64_t how_long)
{
	n->op = op;
	n->confirm = t;
	n->busy_from = t + n->cfg.busy.tWB;
	n->busy_to = n->busy_from + how_long;
}

/* The busy time is over by t: its result, at the moment it ended. */
static void settle(struct onfi *n, uint64_t t)
{
	if (n->op == BUSY_NOT || t < n->busy_to)
		return;
	switch (n->op) {
	case BUSY_READ:
		array_read(n->array, n->block, n->page, n->reg);
		n->out = n->reg;
		n->out_len = n->page_bytes;
		n->out_wraps = 0;
		break;
	case BUSY_PARAMETERS:
		n->out = n->parameters;
		n->out_len = sizeof(n->parameters);
		n->out_wraps = 0;
		n->column = 0;
		break;
	case BUSY_ARRAY:
		n->fail = array_finish(n->array) ? SR_FAIL : 0;
		break;
	case BUSY_NOT:
	case BUSY_POWER_ON:
	case BUSY_RESET:
		break;
	}
	n->op = BUSY_NOT;
	n->at.ready = n->busy_to;
}

/* How long the array has been at work by t: 0 in the tWB before it starts. */
static uint64_t worked(const struct onfi *n, uint64_t t)
{
	return t > n->busy_from ? t - n->busy_from : 0;
}

/* A program or erase stops where it is at time t: power loss, or a RESET. */
static void interrupt(struct onfi *n, uint64_t t)
{
	if (n->op == BUSY_ARRAY)
		array_interrupt(n->array, worked(n, t), n->busy_to - n->busy_from);
}

/* ------------------------------------------------------------------ command cycles */

/* Is there a page, or the parameter page, whose data output can go on? */
static int has_page_out(const struct onfi *n)
{
	return n->out && (n->out == n->reg || n->out == n->parameters);
}

static void confirm(struct onfi *n, uint64_t t, uint8_t c)
{
	const struct nand_geometry *g = &n->cfg.array.geo;
	const uint8_t *row = n->address;
	uint8_t first = c == CMD_READ_GO ? CMD_READ : c == CMD_PROGRAM_GO ? CMD_PROGRAM : CMD_ERASE;
	unsigned cycles = first == CMD_ERASE ? n->cfg.row_cycles : 2u + n->cfg.row_cycles, i;
	enum array_rule rule = ARRAY_RULE_OK;
	uint32_t r = 0;

	if (n->cmd != first || n->naddress != cycles || n->column_cmd != CMD_NONE) {
		protocol(n, t, "a second command cycle without its first and all the address cycles");
		return;
	}
	n->cmd = CMD_NONE;
	n->phase = PH_IDLE;
	if (first != CMD_READ && !(n->pins & ONFI_WP_N)) {
		n->fail = SR_FAIL;	/* write protected (2.16): nothing happens, and it is not busy */
		return;
	}
	if (first != CMD_ERASE)
		row += 2;
	for (i = 0; i < n->cfg.row_cycles; i++)
		r |= (uint32_t)row[i] << (8 * i);
	n->block = r / g->pages_per_block;
	n->page = r % g->pages_per_block;
	if (n->block >= g->blocks) {
		protocol(n, t, "a block that does not exist");
		return;
	}
	switch (first) {
	case CMD_READ:
		n->phase = PH_DATA_OUT;
		n->out = NULL;
		n->column = n->address[0] | (uint32_t)n->address[1] << 8;
		go_busy(n, t, BUSY_READ, n->cfg.busy.tR);
		break;
	case CMD_PROGRAM:
		rule = array_start_program(n->array, n->block, n->page, n->reg);
		go_busy(n, t, BUSY_ARRAY, n->cfg.busy.tPROG);
		break;
	default:
		array_start_erase(n->array, n->block);
		go_busy(n, t, BUSY_ARRAY, n->cfg.busy.tBERS);
		break;
	}
	if (rule != ARRAY_RULE_OK)
		violate(n, t, ONFI_ARRAY, 0, 0, array_rule_str(rule));
}

static void command(struct onfi *n, uint64_t t, uint8_t c)
{
	int busy = n->op != BUSY_NOT;	/* also in the tWB before R/B# falls */

	if (c == CMD_RESET) {		/* accepted in any state but one (5.3) */
		if (n->op == BUSY_POWER_ON)
			protocol(n, t, "RESET before R/B# went high after power on");
		interrupt(n, t);
		n->needs_reset = 0;
		n->phase = PH_IDLE;
		n->cmd = n->column_cmd = CMD_NONE;
		n->fail = 0;		/* 7.2.5, L_RST_Complete */
		n->out = NULL;
		go_busy(n, t, BUSY_RESET, n->cfg.busy.tRST);
		return;
	}
	if (n->needs_reset) {
		protocol(n, t, "a command before RESET after power on");
		return;
	}
	if (c == CMD_STATUS) {
		n->phase = PH_STATUS;
		return;
	}
	if (busy) {
		protocol(n, t, "a command while busy");
		return;
	}
	switch (c) {
	case CMD_READ_GO:
	case CMD_PROGRAM_GO:
	case CMD_ERASE_GO:
		confirm(n, t, c);
		return;
	case CMD_COLUMN:
		if (!has_page_out(n)) {
			protocol(n, t, "change read column with no page to read");
			return;
		}
		n->column_cmd = c;
		n->ncolumn = 0;
		n->phase = PH_ADDRESS;
		return;
	case CMD_COLUMN_GO:
		if (n->column_cmd != CMD_COLUMN || n->ncolumn != 2) {
			protocol(n, t, "E0h without 05h and two address cycles");
			return;
		}
		n->column_cmd = CMD_NONE;
		n->column = n->column_address[0] | (uint32_t)n->column_address[1] << 8;
		n->at.column = t;
		n->phase = PH_DATA_OUT;
		return;
	case CMD_WRITE_COLUMN:
		if (n->phase != PH_DATA_IN) {
			protocol(n, t, "change write column outside a program's data");
			return;
		}
		n->column_cmd = c;
		n->ncolumn = 0;
		n->phase = PH_ADDRESS;
		return;
	case CMD_PROGRAM:
		memset(n->reg, 0xFF, n->page_bytes);
		n->out = NULL;
		break;
	case CMD_READ_ID:
	case CMD_PARAMETERS:
		n->out = NULL;
		break;
	case CMD_READ:			/* with no address cycle after it: data output goes on (5.14) */
	case CMD_ERASE:
		break;
	default:
		protocol(n, t, "a command this NAND does not have");
		return;
	}
	n->cmd = c;
	n->column_cmd = CMD_NONE;
	n->naddress = 0;
	n->phase = PH_ADDRESS;
}

static void address(struct onfi *n, uint64_t t, uint8_t a)
{
	if (n->phase == PH_ADDRESS && n->column_cmd != CMD_NONE) {
		if (n->ncolumn == 2) {
			protocol(n, t, "more than two column address cycles");
			return;
		}
		n->column_address[n->ncolumn++] = a;
		if (n->column_cmd == CMD_WRITE_COLUMN && n->ncolumn == 2) {
			n->column_cmd = CMD_NONE;
			n->column = n->column_address[0] | (uint32_t)n->column_address[1] << 8;
			n->at.column = t;
			n->phase = PH_DATA_IN;
		}
		return;
	}
	if (n->phase != PH_ADDRESS && n->phase != PH_DATA_IN) {
		protocol(n, t, "an address cycle with no command");
		return;
	}
	if (n->naddress == sizeof(n->address)) {
		protocol(n, t, "more than five address cycles");
		return;
	}
	n->address[n->naddress++] = a;
	if (n->cmd == CMD_READ_ID && n->naddress == 1) {
		static const uint8_t signature[4] = { 'O', 'N', 'F', 'I' };

		if (a != 0x00 && a != 0x20)
			protocol(n, t, "a READ ID address other than 00h and 20h");
		n->out = a == 0x20 ? signature : n->cfg.id;
		n->out_len = 4;
		n->out_wraps = a != 0x20;	/* 5.6: what follows the ID is the manufacturer's choice */
		n->column = 0;
		n->phase = PH_DATA_OUT;
	} else if (n->cmd == CMD_PARAMETERS && n->naddress == 1) {
		if (a != 0x00)
			protocol(n, t, "a READ PARAMETER PAGE address other than 00h");
		n->phase = PH_DATA_OUT;
		go_busy(n, t, BUSY_PARAMETERS, n->cfg.busy.tR);
	} else if (n->cmd == CMD_PROGRAM && n->naddress == 2u + n->cfg.row_cycles) {
		n->column = n->address[0] | (uint32_t)n->address[1] << 8;
		n->at.address = t;
		n->phase = PH_DATA_IN;
	}
}

static void data_in(struct onfi *n, uint64_t t, uint8_t d)
{
	if (n->phase != PH_DATA_IN) {
		protocol(n, t, "a data cycle outside a program's data");
		return;
	}
	check(n, t, n->at.address, ONFI_tADL);
	n->at.address = LONG_AGO;		/* it is about the first data only */
	check(n, t, n->at.column, ONFI_tCCS);
	if (n->column < n->page_bytes)
		n->reg[n->column] = d;
	else
		protocol(n, t, "data past the end of the page");
	n->column++;
}

/* ------------------------------------------------------------------ edges */

/* WE# rose while the NAND was selected: it latches the cycle, with the other pins as they were. */
static void latch(struct onfi *n, uint64_t t, unsigned pins)
{
	uint8_t d = n->dq;

	check(n, t, n->at.we_fall, ONFI_tWP);
	check(n, t, n->at.ce_fall, ONFI_tCS);
	check(n, t, n->at.cle, ONFI_tCLS);
	check(n, t, n->at.ale, ONFI_tALS);
	check(n, t, n->at.dq, ONFI_tDS);
	n->at.latch = t;
	if (!(pins & ONFI_RE_N))
		protocol(n, t, "WE# rose while RE# was low");
	if (n->dq_oe != 0xFF) {
		protocol(n, t, "a cycle latched while the host did not drive DQ");
		d &= n->dq_oe;
	}
	if ((pins & ONFI_CLE) && (pins & ONFI_ALE))
		protocol(n, t, "CLE and ALE both high");
	else if (pins & ONFI_CLE)
		command(n, t, d);
	else if (pins & ONFI_ALE)
		address(n, t, d);
	else
		data_in(n, t, d);
}

/* CE# and RE# are both low from now on: a data output cycle begins (Table 15). */
static void read_begins(struct onfi *n, uint64_t t, unsigned pins)
{
	int is_status = n->phase == PH_STATUS;
	uint64_t by_re = n->at.re_fall + n->cfg.time[ONFI_tREA];
	uint64_t by_ce = n->at.ce_fall + n->cfg.time[ONFI_tCEA];

	check(n, t, n->at.re_rise, ONFI_tREH);
	check(n, t, n->at.re_cycle, ONFI_tRC);
	check(n, t, n->at.latch, ONFI_tWHR);
	check(n, t, n->at.cle, ONFI_tCLR);
	check(n, t, n->at.ale, ONFI_tAR);
	if (pins & (ONFI_CLE | ONFI_ALE))
		protocol(n, t, "RE# fell with CLE or ALE high");
	if (n->dq_oe)
		protocol(n, t, "RE# fell while the host drives DQ");
	else
		check(n, t, n->at.dq_release, ONFI_tIR);
	if (!is_status) {		/* Table 19: "data only" */
		check(n, t, n->at.ready, ONFI_tRR);
		check(n, t, n->at.column, ONFI_tCCS);
	}
	n->at.re_cycle = t;
	n->re_ours = 1;

	if (n->phase == PH_ADDRESS && n->cmd == CMD_READ && !n->naddress && has_page_out(n))
		n->phase = PH_DATA_OUT;	/* 00h alone, after a status: back to the data (5.14) */
	n->read_status = is_status;
	n->byte = 0x00;
	if (!is_status) {
		if (n->phase != PH_DATA_OUT || !n->out)
			protocol(n, t, "RE# fell with no data to give");
		else if (n->column < n->out_len || n->out_wraps)
			n->byte = n->out[n->column % n->out_len];
		else
			protocol(n, t, "data read past the end");
	}
	n->reading = 1;
	n->drive_from = t;
	n->drive_until = n->valid_until = NEVER;
	n->valid_from = (int64_t)(by_ce - by_re) > 0 ? by_ce : by_re;	/* LONG_AGO is below 0 */
}

static uint64_t earlier(uint64_t a, uint64_t b)
{
	return a < b ? a : b;
}

/* RE# or CE# rose and ended the cycle. The other one may still rise and release DQ sooner. */
static void read_ends(struct onfi *n, uint64_t t, uint64_t hold, uint64_t release)
{
	if (n->reading) {
		n->reading = 0;
		if (n->read_status) {
			n->byte = status(n, t);
			n->read_status = 0;
		} else if (n->phase == PH_DATA_OUT) {
			n->column++;
		}
	}
	n->valid_until = earlier(n->valid_until, t + hold);
	n->drive_until = earlier(n->drive_until, t + release);
}

static void power_off(struct onfi *n, uint64_t t)
{
	struct onfi_cut cut = { .t = t };

	if (n->op == BUSY_ARRAY) {
		cut.op = array_busy_with(n->array);
		cut.block = n->block;
		cut.page = cut.op == ARRAY_PROGRAM ? n->page : 0;
		cut.since_confirm = t - n->confirm;
		cut.elapsed = worked(n, t);
		cut.total = n->busy_to - n->busy_from;
	}
	interrupt(n, t);
	n->cut = cut;
	n->ncuts++;
	forget(n);
}

static void power_on(struct onfi *n, uint64_t t)
{
	forget(n);
	n->cut.off_for = t - n->cut.t;
	n->op = BUSY_POWER_ON;
	n->busy_from = t;
	n->busy_to = t + n->cfg.busy.tPOR;
}

/* With CE# and RE# low the NAND drives DQ (Table 15), also when they are low as the supply comes on; nobody knows what, then. */
static void check_conflict(struct onfi *n, uint64_t t)
{
	uint8_t byte;
	int nand = onfi_dq(n, t, &byte) || !(n->pins & (ONFI_CE_N | ONFI_RE_N));
	int both = n->dq_oe && (n->pins & ONFI_POWER) && nand;

	if (both && !n->conflict)
		violate(n, t, ONFI_BUS_CONFLICT, 0, 0, "the host and the NAND both drive DQ");
	n->conflict = both;
}

void onfi_drive(struct onfi *n, uint64_t t, unsigned pins, uint8_t dq, uint8_t dq_oe)
{
	unsigned old = n->pins, rose = pins & ~old, fell = old & ~pins;
	uint8_t old_dq = n->dq, old_oe = n->dq_oe;

	assert(t >= n->now);
	n->now = t;
	settle(n, t);
	check_supply(n, t);
	n->changed = t;
	if (fell & ONFI_POWER) {
		n->off_at = t;
		n->on_at = NEVER;
		n->told = 0;
	} else if (rose & ONFI_POWER) {
		n->on_at = t;
	}
	if (!(pins & old & ONFI_POWER) || t < n->on_at + n->cfg.on_low) {	/* off, or not up yet: it hears nothing */
		n->pins = pins;
		n->dq = dq;
		n->dq_oe = dq_oe;
		if (fell & ONFI_POWER)
			power_off(n, t);
		else if (rose & ONFI_POWER)
			power_on(n, t);
		check_conflict(n, t);
		return;
	}

	/* The strobes first: they see the other pins as they were just before this instant. */
	if (rose & ONFI_WE_N) {
		if (!(old & ONFI_CE_N))
			latch(n, t, old);
		n->we_ours = 0;
	}
	if (fell & ONFI_WE_N) {
		n->at.we_fall = t;
		if (!(pins & ONFI_CE_N)) {
			check(n, t, n->at.latch, ONFI_tWH);
			check(n, t, n->at.we_cycle, ONFI_tWC);
			check(n, t, n->at.re_rise, ONFI_tRHW);
			check(n, t, n->at.wp, ONFI_tWW);
			n->at.we_cycle = t;
			n->we_ours = 1;
		}
	}
	if ((rose & ONFI_RE_N) && n->re_ours) {
		check(n, t, n->at.re_fall, ONFI_tRP);
		n->at.re_rise = t;
		n->re_ours = 0;
	}
	if (fell & ONFI_CE_N)
		n->at.ce_fall = t;
	if (fell & ONFI_RE_N)
		n->at.re_fall = t;
	if (n->drive_from != NEVER) {
		if (rose & ONFI_RE_N)
			read_ends(n, t, n->cfg.time[ONFI_tRHOH], n->cfg.time[ONFI_tRHZ]);
		if (rose & ONFI_CE_N)
			read_ends(n, t, n->cfg.time[ONFI_tCOH], n->cfg.time[ONFI_tCHZ]);
	}
	if (rose & ONFI_CE_N) {
		check(n, t, n->at.latch, ONFI_tCH);
		if (n->we_ours)
			protocol(n, t, "CE# rose while WE# was low");
	}

	/* The latched pins must hold after WE# rises. */
	if ((rose | fell) & ONFI_CLE) {
		check(n, t, n->at.latch, ONFI_tCLH);
		n->at.cle = t;
	}
	if ((rose | fell) & ONFI_ALE) {
		check(n, t, n->at.latch, ONFI_tALH);
		n->at.ale = t;
	}
	if (dq_oe != old_oe || ((dq ^ old_dq) & dq_oe)) {
		if (old_oe)
			check(n, t, n->at.latch, ONFI_tDH);
		if (old_oe & ~dq_oe)
			n->at.dq_release = t;
		n->at.dq = t;
	}
	if ((rose | fell) & ONFI_WP_N) {
		if (n->op != BUSY_NOT)
			protocol(n, t, "WP# changed while a command was executing");
		n->at.wp = t;
	}
	n->pins = pins;
	n->dq = dq;
	n->dq_oe = dq_oe;

	if ((fell & (ONFI_RE_N | ONFI_CE_N)) && !(pins & (ONFI_RE_N | ONFI_CE_N)))
		read_begins(n, t, old);

	check_conflict(n, t);
}

/* ------------------------------------------------------------------ outputs */

int onfi_rb(const struct onfi *n, uint64_t t)
{
	return (n->pins & ONFI_POWER) && !is_busy(n, t);
}

int onfi_dq(const struct onfi *n, uint64_t t, uint8_t *dq)
{
	if (n->drive_from == NEVER || t < n->drive_from || t > n->drive_until)
		return 0;
	*dq = n->read_status ? status(n, t) : n->byte;
	if (t < n->valid_from || t > n->valid_until)
		*dq ^= 0xA5;		/* sampled too early or too late: garbage */
	return 1;
}

uint64_t onfi_next_change(const struct onfi *n, uint64_t t)
{
	uint64_t next = NEVER, when[5];
	int i, k = 0;

	if (n->op != BUSY_NOT) {
		when[k++] = n->busy_from;
		when[k++] = n->busy_to;
	}
	if (n->drive_from != NEVER) {
		when[k++] = n->valid_from;
		if (n->valid_until != NEVER)
			when[k++] = n->valid_until + 1;
		if (n->drive_until != NEVER)
			when[k++] = n->drive_until + 1;
	}
	for (i = 0; i < k; i++)
		if (when[i] > t && when[i] < next)
			next = when[i];
	return next;
}

/* ------------------------------------------------------------------ for the checker */

uint32_t onfi_violations(const struct onfi *n)
{
	return n->nviolations;
}

const struct onfi_violation *onfi_violation(const struct onfi *n, uint32_t i)
{
	return i < n->nviolations && i < ONFI_KEPT ? &n->violation[i] : NULL;
}

void onfi_clear_violations(struct onfi *n)
{
	n->nviolations = 0;
}

uint64_t onfi_tightest(const struct onfi *n, enum onfi_name name)
{
	return name < ONFI_NHOST && n->tightest[name] < (uint64_t)1 << 61 ? n->tightest[name] : NEVER;
}

uint32_t onfi_cuts(const struct onfi *n)
{
	return n->ncuts;
}

const struct onfi_cut *onfi_last_cut(const struct onfi *n)
{
	return n->ncuts ? &n->cut : NULL;
}

struct array *onfi_array(struct onfi *n)
{
	return n->array;
}

void onfi_settle(struct onfi *n, uint64_t t)
{
	settle(n, t);
	check_supply(n, t);
}

const uint8_t *onfi_parameter_page(const struct onfi *n)
{
	return n->parameters;
}
