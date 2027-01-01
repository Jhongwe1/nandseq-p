/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The cells of a NAND flash. See array.h.
 */
#include "array.h"

#include <stdlib.h>
#include <string.h>

#include "keel/nand.h"
#include "keel/rng.h"

/* What the model knows about a page and no host can read back. */
struct page {
	uint8_t programs;	/* since the last erase; stops at 255 */
	uint8_t torn;		/* its last program, or its block's last erase, did not finish */
};

struct block {
	uint8_t *cells;		/* page after page; NULL while every bit is 1 */
	uint8_t *weak;		/* like cells: 1 for a weak one; NULL while there is none */
	struct page *pages;
	uint8_t factory_bad;
	uint8_t failed;		/* a program or erase has failed since the last good erase */
	uint8_t fail_program, fail_erase;	/* the next one will */
};

struct array {
	struct array_config cfg;
	uint32_t page_bytes;
	struct keel_nand *rules;
	struct block *blocks;
	struct page *pages;	/* every block's, in one piece */

	enum array_op op;	/* in flight */
	uint32_t block, page;
	uint8_t *data;		/* the page being programmed */
	uint8_t *blank;		/* a page of 1s */
	uint64_t looks;		/* reads of a page with weak cells, over the whole life of the flash */
};

static struct keel_nand_addr at(uint32_t block, uint32_t page)
{
	struct keel_nand_addr addr = { .block = block, .page = page };

	return addr;
}

static struct keel_nand *create_rules(const struct array_config *cfg)
{
	const struct nand_geometry *g = &cfg->geo;
	struct keel_nand_geometry kg = {
		.channels = 1, .dies_per_channel = 1, .planes_per_die = 1,
		.blocks_per_plane = g->blocks, .pages_per_block = g->pages_per_block,
		.page_size = g->page_size, .oob_size = g->spare_size,
		.endurance = cfg->endurance,
	};

	return keel_nand_create(&kg);
}

struct array *array_create(const struct array_config *cfg)
{
	const struct nand_geometry *g = &cfg->geo;
	struct array *a = calloc(1, sizeof(*a));
	uint32_t b;

	if (!a)
		return NULL;
	a->cfg = *cfg;
	if (!a->cfg.programs_per_page)
		a->cfg.programs_per_page = 1;
	a->page_bytes = nand_page_bytes(g);
	a->rules = create_rules(cfg);
	if (!a->rules)
		goto fail;
	a->blocks = calloc(g->blocks, sizeof(*a->blocks));
	a->pages = calloc((size_t)g->blocks * g->pages_per_block, sizeof(*a->pages));
	a->data = malloc(a->page_bytes);
	a->blank = malloc(a->page_bytes);
	if (!a->blocks || !a->pages || !a->data || !a->blank)
		goto fail;
	for (b = 0; b < g->blocks; b++)
		a->blocks[b].pages = a->pages + (size_t)b * g->pages_per_block;
	memset(a->blank, 0xFF, a->page_bytes);
	return a;
fail:
	array_destroy(a);
	return NULL;
}

/* Every bit is 1 again, for good */
static void forget_cells(struct block *b)
{
	free(b->cells);
	free(b->weak);
	b->cells = b->weak = NULL;
}

void array_destroy(struct array *a)
{
	uint32_t b;

	if (!a)
		return;
	for (b = 0; a->blocks && b < a->cfg.geo.blocks; b++)
		forget_cells(&a->blocks[b]);
	free(a->blocks);
	free(a->pages);
	free(a->data);
	free(a->blank);
	keel_nand_destroy(a->rules);
	free(a);
}

/* The cells of a page, allocated with their block the first time a bit in it has to be 0. */
static uint8_t *cells_of(struct array *a, struct block *b, uint32_t page)
{
	size_t n = (size_t)a->cfg.geo.pages_per_block * a->page_bytes;

	if (!b->cells) {
		b->cells = malloc(n);
		if (!b->cells)
			abort();	/* nothing sensible can follow, and a wrong bit would be worse */
		memset(b->cells, 0xFF, n);
	}
	return b->cells + (size_t)page * a->page_bytes;
}

void array_look(const struct array *a, uint32_t block, uint32_t page, uint8_t *buf)
{
	const struct block *b = &a->blocks[block];

	memcpy(buf, b->cells ? b->cells + (size_t)page * a->page_bytes : a->blank, a->page_bytes);
}

void array_read(struct array *a, uint32_t block, uint32_t page, uint8_t *buf)
{
	const uint8_t *weak = a->blocks[block].weak;
	uint64_t dice = 0, s = a->cfg.seed ^ a->looks;
	uint32_t i, any = 0;

	array_look(a, block, page, buf);
	if (!weak)
		return;
	weak += (size_t)page * a->page_bytes;
	for (i = 0; i < a->page_bytes; i++, dice >>= 8) {
		if (i % 8 == 0)
			dice = keel_splitmix64(&s);
		buf[i] ^= weak[i] & (uint8_t)dice;
		any |= weak[i];
	}
	a->looks += any != 0;
}

/* ------------------------------------------------------------------ interrupted operations */

#define WHEN_ONE	(1u << 24)

/* When does this cell change, as a part of the operation's time? The hash never changes, so a cell that has
 * flipped by some time has also flipped by any later time. */
static uint64_t cell_when(const struct array *a, uint32_t block, uint32_t page, uint32_t bit)
{
	uint64_t s = a->cfg.seed + (a->op == ARRAY_ERASE);
	uint64_t h = keel_splitmix64(&s);

	h ^= (uint64_t)block << 40 | (uint64_t)page << 24 | bit;
	return keel_splitmix64(&h) >> 40;
}

/* Moves a page part of the way to `to`. A program can only clear bits and an erase only set them. */
static void tear_page(struct array *a, struct block *b, uint32_t page, const uint8_t *to,
		      uint64_t elapsed, uint64_t total)
{
	uint8_t *cell = cells_of(a, b, page), *weak = NULL;
	uint64_t half = (uint64_t)a->cfg.weak * WHEN_ONE / 20000;	/* of the time in which a cell is neither */
	uint32_t i, k;

	if (half && !b->weak) {
		b->weak = calloc(a->cfg.geo.pages_per_block, a->page_bytes);
		if (!b->weak)
			abort();
	}
	if (half)
		weak = b->weak + (size_t)page * a->page_bytes;
	for (i = 0; i < a->page_bytes; i++) {
		uint8_t change = a->op == ARRAY_PROGRAM ? (uint8_t)(cell[i] & ~to[i]) : (uint8_t)(to[i] & ~cell[i]);

		for (k = 0; change >> k; k++) {
			uint64_t when;

			if (!(change >> k & 1))
				continue;
			when = cell_when(a, a->block, page, i * 8 + k);
			if (when * total < elapsed * WHEN_ONE)
				cell[i] ^= (uint8_t)(1u << k);
			if (weak && (when + half) * total > elapsed * WHEN_ONE && when * total < elapsed * WHEN_ONE + half * total)
				weak[i] |= (uint8_t)(1u << k);
		}
	}
	b->pages[page].torn = 1;
}

/* The operation in flight stops there: its bits, and what it leaves for the rules to know. */
static void tear(struct array *a, uint64_t elapsed, uint64_t total)
{
	struct block *b = &a->blocks[a->block];
	uint32_t p;

	if (a->op == ARRAY_PROGRAM) {
		tear_page(a, b, a->page, a->data, elapsed, total);
		return;
	}
	for (p = 0; p < a->cfg.geo.pages_per_block; p++) {
		tear_page(a, b, p, a->blank, elapsed, total);
		b->pages[p].programs = UINT8_MAX;	/* nothing goes in before a good erase */
	}
}

/* ------------------------------------------------------------------ operations */

enum array_rule array_start_program(struct array *a, uint32_t block, uint32_t page, const uint8_t *buf)
{
	const struct block *b = &a->blocks[block];
	uint32_t next = keel_nand_write_pointer(a->rules, at(block, 0));
	uint32_t programs = b->pages[page].programs;

	a->op = ARRAY_PROGRAM;
	a->block = block;
	a->page = page;
	memcpy(a->data, buf, a->page_bytes);
	if (b->factory_bad || b->failed)
		return ARRAY_RULE_OK;	/* a host may try, to write the bad block marker */
	if (page < next)
		return programs && programs < a->cfg.programs_per_page ? ARRAY_RULE_OK : ARRAY_RULE_NOT_ERASED;
	if (page > next && !a->cfg.allow_skips)
		return ARRAY_RULE_ORDER;
	return ARRAY_RULE_OK;
}

void array_start_erase(struct array *a, uint32_t block)
{
	a->op = ARRAY_ERASE;
	a->block = block;
	a->page = 0;
}

/* Tells Keel's rules about the operation in flight; fail 1 makes it a failed one. Returns 1 when it
 * failed. Pages left out on the way to this one count as used, so going back to one is reported. */
static int follow(struct array *a, int fail)
{
	struct block *b = &a->blocks[a->block];
	uint32_t next;

	if (a->op == ARRAY_ERASE) {
		if (fail || b->fail_erase)
			keel_nand_inject_fault(a->rules, at(a->block, 0), KEEL_NAND_FAULT_ERASE);
		b->fail_erase = 0;
		return keel_nand_erase(a->rules, at(a->block, 0)) != KEEL_NAND_OK;
	}
	if (b->pages[a->page].programs < UINT8_MAX)
		b->pages[a->page].programs++;
	next = keel_nand_write_pointer(a->rules, at(a->block, 0));
	if (a->page < next && !b->factory_bad) {	/* a partial program, or a broken rule */
		fail |= b->fail_program;
		b->fail_program = 0;
		return fail;
	}
	for (; next < a->page; next++)
		keel_nand_program(a->rules, at(a->block, next), a->blank, a->blank);
	if (fail || b->fail_program)
		keel_nand_inject_fault(a->rules, at(a->block, 0), KEEL_NAND_FAULT_PROGRAM);
	b->fail_program = 0;
	return keel_nand_program(a->rules, at(a->block, a->page), a->data, a->data + a->cfg.geo.page_size) !=
	       KEEL_NAND_OK;
}

int array_will_fail(const struct array *a)
{
	const struct block *b = &a->blocks[a->block];

	if (b->factory_bad)
		return 1;
	if (a->op == ARRAY_ERASE)
		return b->fail_erase ||
		       (a->cfg.endurance && array_erase_count(a, a->block) >= a->cfg.endurance);
	return b->fail_program;
}

int array_finish(struct array *a)
{
	struct block *b = &a->blocks[a->block];
	int failed = follow(a, 0);
	uint8_t *cell;
	uint32_t i;

	if (b->factory_bad) {
		;		/* its cells never change, so the marker stays */
	} else if (failed) {
		tear(a, 1, 2);
		b->failed = 1;
	} else if (a->op == ARRAY_PROGRAM) {
		cell = cells_of(a, b, a->page);
		for (i = 0; i < a->page_bytes; i++)
			cell[i] &= a->data[i];
		for (i = 0; b->weak && i < a->page_bytes; i++)
			b->weak[(size_t)a->page * a->page_bytes + i] &= a->data[i];
	} else {
		forget_cells(b);
		memset(b->pages, 0, a->cfg.geo.pages_per_block * sizeof(*b->pages));
		b->failed = 0;
	}
	a->op = ARRAY_IDLE;
	return failed;
}

void array_interrupt(struct array *a, uint64_t elapsed, uint64_t total)
{
	if (a->op != ARRAY_IDLE && elapsed && !a->blocks[a->block].factory_bad) {
		follow(a, 1);
		tear(a, elapsed, total);
	}
	a->op = ARRAY_IDLE;
}

enum array_op array_busy_with(const struct array *a)
{
	return a->op;
}

/* ------------------------------------------------------------------ bad blocks, questions */

void array_mark_factory_bad(struct array *a, uint32_t block)
{
	struct block *b = &a->blocks[block];

	memset(cells_of(a, b, 0), 0x00, (size_t)a->cfg.geo.pages_per_block * a->page_bytes);
	b->factory_bad = 1;
	keel_nand_mark_factory_bad(a->rules, at(block, 0));
}

void array_fail_next(struct array *a, uint32_t block, enum array_op op)
{
	if (op == ARRAY_ERASE)
		a->blocks[block].fail_erase = 1;
	else if (op == ARRAY_PROGRAM)
		a->blocks[block].fail_program = 1;
}

uint32_t array_erase_count(const struct array *a, uint32_t block)
{
	return keel_nand_erase_count(a->rules, at(block, 0));
}

int array_is_torn(const struct array *a, uint32_t block, uint32_t page)
{
	return a->blocks[block].pages[page].torn;
}

/* ------------------------------------------------------------------ a file */

#define MAGIC	0x31595241u	/* "ARY1" */

enum block_flag {
	FLAG_FACTORY_BAD = 1,
	FLAG_FAILED = 2,
	FLAG_FAIL_PROGRAM = 4,
	FLAG_FAIL_ERASE = 8,
	FLAG_CELLS = 16,
	FLAG_WEAK = 32,
};

/* 32 bits, the lowest byte first on every machine */
static void put(FILE *f, uint32_t v)
{
	int i;

	for (i = 0; i < 4; i++)
		fputc((int)(v >> (8 * i) & 0xFF), f);
}

static uint32_t get(FILE *f)
{
	uint32_t v = 0;
	int i;

	for (i = 0; i < 4; i++)
		v |= (uint32_t)(fgetc(f) & 0xFF) << (8 * i);
	return v;
}

int array_save(const struct array *a, FILE *f)
{
	const struct nand_geometry *g = &a->cfg.geo;
	size_t n = (size_t)g->pages_per_block * a->page_bytes;
	uint32_t i, p;

	put(f, MAGIC);
	put(f, g->page_size);
	put(f, g->spare_size);
	put(f, g->pages_per_block);
	put(f, g->blocks);
	put(f, (uint32_t)a->looks);
	put(f, (uint32_t)(a->looks >> 32));
	for (i = 0; i < g->blocks; i++) {
		const struct block *b = &a->blocks[i];

		put(f, (b->factory_bad ? FLAG_FACTORY_BAD : 0u) | (b->failed ? FLAG_FAILED : 0u) |
		       (b->fail_program ? FLAG_FAIL_PROGRAM : 0u) | (b->fail_erase ? FLAG_FAIL_ERASE : 0u) |
		       (b->cells ? FLAG_CELLS : 0u) | (b->weak ? FLAG_WEAK : 0u));
		put(f, keel_nand_erase_count(a->rules, at(i, 0)));
		put(f, keel_nand_write_pointer(a->rules, at(i, 0)));
		for (p = 0; p < g->pages_per_block; p++) {
			fputc(b->pages[p].programs, f);
			fputc(b->pages[p].torn, f);
		}
		if (b->cells)
			fwrite(b->cells, 1, n, f);
		if (b->weak)
			fwrite(b->weak, 1, n, f);
	}
	return ferror(f) || a->op != ARRAY_IDLE ? -1 : 0;
}

/* Brings Keel's rules to where they were for a block: so many erases, then this page is the next one */
static int replay_rules(struct array *a, uint32_t block, uint32_t erases, uint32_t next)
{
	uint32_t i;

	for (i = 0; i < erases; i++)
		keel_nand_erase(a->rules, at(block, 0));
	for (i = keel_nand_write_pointer(a->rules, at(block, 0)); i < next; i++)
		if (keel_nand_program(a->rules, at(block, i), a->blank, a->blank) != KEEL_NAND_OK)
			return -1;
	return i == next ? 0 : -1;
}

static uint8_t *get_bytes(FILE *f, size_t n)
{
	uint8_t *p = malloc(n);

	if (p && fread(p, 1, n, f) != n) {
		free(p);
		p = NULL;
	}
	return p;
}

int array_load(struct array *a, FILE *f)
{
	const struct nand_geometry *g = &a->cfg.geo;
	size_t n = (size_t)g->pages_per_block * a->page_bytes;
	uint32_t i, p;

	if (get(f) != MAGIC || get(f) != g->page_size || get(f) != g->spare_size || get(f) != g->pages_per_block ||
	    get(f) != g->blocks || a->op != ARRAY_IDLE)
		return -1;
	a->looks = get(f);
	a->looks |= (uint64_t)get(f) << 32;
	keel_nand_destroy(a->rules);
	a->rules = create_rules(&a->cfg);
	if (!a->rules)
		return -1;
	for (i = 0; i < g->blocks; i++) {
		struct block *b = &a->blocks[i];
		uint32_t flags = get(f), erases = get(f), next = get(f);

		forget_cells(b);
		b->factory_bad = !!(flags & FLAG_FACTORY_BAD);
		b->failed = !!(flags & FLAG_FAILED);
		b->fail_program = !!(flags & FLAG_FAIL_PROGRAM);
		b->fail_erase = !!(flags & FLAG_FAIL_ERASE);
		for (p = 0; p < g->pages_per_block; p++) {
			b->pages[p].programs = (uint8_t)fgetc(f);
			b->pages[p].torn = (uint8_t)fgetc(f);
		}
		if (flags & FLAG_CELLS && !(b->cells = get_bytes(f, n)))
			return -1;
		if (flags & FLAG_WEAK && !(b->weak = get_bytes(f, n)))
			return -1;
		if (replay_rules(a, i, erases, b->factory_bad ? 0 : next))
			return -1;
		if (b->factory_bad)
			keel_nand_mark_factory_bad(a->rules, at(i, 0));
	}
	return ferror(f) || feof(f) ? -1 : 0;
}

const char *array_rule_str(enum array_rule rule)
{
	switch (rule) {
	case ARRAY_RULE_OK:
		return "ok";
	case ARRAY_RULE_NOT_ERASED:
		return "program of a page that is not erased";
	case ARRAY_RULE_ORDER:
		return "program of a page before its turn in the block";
	}
	return "unknown";
}
