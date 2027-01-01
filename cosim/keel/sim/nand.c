/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * Keel NAND model, v1. See include/keel/nand.h for the rules it enforces.
 *
 * Storage is sparse: a page has a buffer only while it holds programmed
 * data, so a realistic geometry costs memory only for what a test writes.
 *
 * The program order is one table for the whole device: order[k] is the k-th
 * page to program in any block, rank[p] its inverse. A block only counts how
 * many pages it has programmed since its last erase; the next page it accepts
 * is order[programmed].
 */
#include "keel/nand.h"

#include <stdlib.h>
#include <string.h>

/* A page whose program failed, or every page of a block whose erase failed. */
static uint8_t failed_page_marker;
#define FAILED (&failed_page_marker)

struct block {
	uint32_t programmed;	/* pages programmed since the last erase, in program order */
	uint32_t erase_count;
	uint8_t factory_bad;
	uint8_t faults;		/* enum keel_nand_fault bits armed for the next operation */
	uint8_t **pages;	/* pages_per_block entries; NULL = erased, FAILED = unreadable */
};

struct keel_nand {
	struct keel_nand_geometry geo;
	size_t nblocks;
	size_t page_bytes;	/* page_size + oob_size */
	uint32_t *order;	/* order[k]: the k-th page to program */
	uint32_t *rank;		/* rank[page]: its position in the order */
	struct block *blocks;
	struct keel_nand_stats stats;
};

/* Largest geometry the model accepts: 2^24 blocks, 2^16 pages per block, 1 MiB pages. */
#define MAX_BLOCKS	(1u << 24)
#define MAX_PAGES	(1u << 16)
#define MAX_PAGE_BYTES	(1u << 20)
#define MAX_BITS	4

static uint32_t bits_of(const struct keel_nand_geometry *g)
{
	return g->bits_per_cell ? g->bits_per_cell : 1;
}

static int cells_ok(const struct keel_nand_geometry *g)
{
	uint32_t bits = bits_of(g);

	if (bits > MAX_BITS || g->pages_per_block % bits)
		return 0;
	switch (g->order) {
	case KEEL_NAND_ORDER_SEQUENTIAL:
	case KEEL_NAND_ORDER_STAGGERED:
		return 1;
	case KEEL_NAND_ORDER_TWO_PASS:
		return g->first_pass_pages >= 1 && g->first_pass_pages < bits;
	}
	return 0;
}

static int geometry_ok(const struct keel_nand_geometry *g, size_t *nblocks)
{
	uint32_t dims[4];
	uint64_t n = 1;
	int i;

	if (!g || !g->pages_per_block || !g->page_size)
		return 0;
	if (g->pages_per_block > MAX_PAGES || g->page_size > MAX_PAGE_BYTES ||
	    g->oob_size > MAX_PAGE_BYTES)
		return 0;
	if (!cells_ok(g))
		return 0;
	dims[0] = g->channels;
	dims[1] = g->dies_per_channel;
	dims[2] = g->planes_per_die;
	dims[3] = g->blocks_per_plane;
	for (i = 0; i < 4; i++) {
		if (!dims[i] || dims[i] > MAX_BLOCKS)
			return 0;
		n *= dims[i];		/* both factors <= 2^24: no overflow */
		if (n > MAX_BLOCKS)
			return 0;
	}
	*nblocks = (size_t)n;
	return 1;
}

/* Fills order[] with the program order the geometry asks for (see enum keel_nand_order). */
static void build_order(const struct keel_nand_geometry *g, uint32_t *order)
{
	uint32_t bits = bits_of(g), wls = g->pages_per_block / bits, k = 0, n, d, bit;

	switch (g->order) {
	case KEEL_NAND_ORDER_SEQUENTIAL:
		for (k = 0; k < g->pages_per_block; k++)
			order[k] = k;
		break;
	case KEEL_NAND_ORDER_STAGGERED:
		/* by word line + bit, then by bit: lower bits (of later word lines) first */
		for (d = 0; d < wls + bits - 1; d++)
			for (bit = 0; bit < bits; bit++)
				if (d >= bit && d - bit < wls)
					order[k++] = (d - bit) * bits + bit;
		break;
	case KEEL_NAND_ORDER_TWO_PASS:
		/* first pass of word line n, then second pass of word line n - 1 */
		for (n = 0; n <= wls; n++) {
			if (n < wls)
				for (bit = 0; bit < g->first_pass_pages; bit++)
					order[k++] = n * bits + bit;
			if (n > 0)
				for (bit = g->first_pass_pages; bit < bits; bit++)
					order[k++] = (n - 1) * bits + bit;
		}
		break;
	}
}

static int addr_ok(const struct keel_nand *nand, struct keel_nand_addr a, int check_page)
{
	const struct keel_nand_geometry *g = &nand->geo;

	return a.ch < g->channels && a.die < g->dies_per_channel &&
	       a.plane < g->planes_per_die && a.block < g->blocks_per_plane &&
	       (!check_page || a.page < g->pages_per_block);
}

static struct block *block_of(const struct keel_nand *nand, struct keel_nand_addr a)
{
	const struct keel_nand_geometry *g = &nand->geo;
	size_t i = (((size_t)a.ch * g->dies_per_channel + a.die) * g->planes_per_die + a.plane) *
		   g->blocks_per_plane + a.block;

	return &nand->blocks[i];
}

struct keel_nand *keel_nand_create(const struct keel_nand_geometry *geo)
{
	struct keel_nand *nand;
	size_t nblocks;
	uint32_t k;

	if (!geometry_ok(geo, &nblocks))
		return NULL;
	nand = calloc(1, sizeof(*nand));
	if (!nand)
		return NULL;
	nand->geo = *geo;
	nand->nblocks = nblocks;
	nand->page_bytes = (size_t)geo->page_size + geo->oob_size;
	nand->order = calloc(geo->pages_per_block, sizeof(*nand->order));
	nand->rank = calloc(geo->pages_per_block, sizeof(*nand->rank));
	nand->blocks = calloc(nblocks, sizeof(*nand->blocks));
	if (!nand->order || !nand->rank || !nand->blocks) {
		keel_nand_destroy(nand);
		return NULL;
	}
	build_order(geo, nand->order);
	for (k = 0; k < geo->pages_per_block; k++)
		nand->rank[nand->order[k]] = k;
	return nand;
}

static void free_pages(struct block *b, uint32_t pages_per_block)
{
	uint32_t p;

	if (!b->pages)
		return;
	for (p = 0; p < pages_per_block; p++) {
		if (b->pages[p] != FAILED)
			free(b->pages[p]);
		b->pages[p] = NULL;
	}
}

void keel_nand_destroy(struct keel_nand *nand)
{
	size_t i;

	if (!nand)
		return;
	for (i = 0; nand->blocks && i < nand->nblocks; i++) {
		free_pages(&nand->blocks[i], nand->geo.pages_per_block);
		free(nand->blocks[i].pages);
	}
	free(nand->blocks);
	free(nand->order);
	free(nand->rank);
	free(nand);
}

const struct keel_nand_geometry *keel_nand_geometry(const struct keel_nand *nand)
{
	return &nand->geo;
}

static enum keel_nand_status reject(struct keel_nand *nand, enum keel_nand_status st)
{
	nand->stats.rejected++;
	return st;
}

static enum keel_nand_status fail(struct keel_nand *nand)
{
	nand->stats.failures++;
	return KEEL_NAND_ERR_FAIL;
}

static int ensure_pages(struct keel_nand *nand, struct block *b)
{
	if (!b->pages)
		b->pages = calloc(nand->geo.pages_per_block, sizeof(*b->pages));
	return b->pages != NULL;
}

enum keel_nand_status keel_nand_read(struct keel_nand *nand, struct keel_nand_addr addr,
				     void *data, void *oob)
{
	const struct block *b;
	const uint8_t *page;

	if (!addr_ok(nand, addr, 1))
		return reject(nand, KEEL_NAND_ERR_ADDR);
	nand->stats.reads++;
	b = block_of(nand, addr);
	if (b->factory_bad) {
		/* as shipped: 00h everywhere, so the first spare byte carries the bad block marker */
		if (data)
			memset(data, 0x00, nand->geo.page_size);
		if (oob)
			memset(oob, 0x00, nand->geo.oob_size);
		return KEEL_NAND_OK;
	}
	page = b->pages ? b->pages[addr.page] : NULL;
	if (page == FAILED) {
		if (data)
			memset(data, 0x00, nand->geo.page_size);
		if (oob)
			memset(oob, 0x00, nand->geo.oob_size);
		return KEEL_NAND_ERR_UNCORRECTABLE;
	}
	if (!page) {
		if (data)
			memset(data, 0xFF, nand->geo.page_size);
		if (oob)
			memset(oob, 0xFF, nand->geo.oob_size);
		return KEEL_NAND_ERASED;
	}
	if (data)
		memcpy(data, page, nand->geo.page_size);
	if (oob)
		memcpy(oob, page + nand->geo.page_size, nand->geo.oob_size);
	return KEEL_NAND_OK;
}

enum keel_nand_status keel_nand_program(struct keel_nand *nand, struct keel_nand_addr addr,
					const void *data, const void *oob)
{
	struct block *b;
	uint8_t *page;
	uint32_t rank;

	if (!addr_ok(nand, addr, 1))
		return reject(nand, KEEL_NAND_ERR_ADDR);
	if (!data || (!oob && nand->geo.oob_size))
		return reject(nand, KEEL_NAND_ERR_ARG);
	b = block_of(nand, addr);
	if (b->factory_bad)
		return fail(nand);
	rank = nand->rank[addr.page];
	if (rank < b->programmed)
		return reject(nand, KEEL_NAND_ERR_NOT_ERASED);
	if (rank > b->programmed)
		return reject(nand, KEEL_NAND_ERR_ORDER);
	if (!ensure_pages(nand, b))
		return reject(nand, KEEL_NAND_ERR_NOMEM);
	if (b->faults & KEEL_NAND_FAULT_PROGRAM) {
		/* the page is used up, with whatever charge the failed program left */
		b->faults &= (uint8_t)~KEEL_NAND_FAULT_PROGRAM;
		b->pages[addr.page] = FAILED;
		b->programmed++;
		return fail(nand);
	}
	page = malloc(nand->page_bytes);
	if (!page)
		return reject(nand, KEEL_NAND_ERR_NOMEM);
	memcpy(page, data, nand->geo.page_size);
	if (nand->geo.oob_size)
		memcpy(page + nand->geo.page_size, oob, nand->geo.oob_size);
	b->pages[addr.page] = page;
	b->programmed++;
	nand->stats.programs++;
	return KEEL_NAND_OK;
}

enum keel_nand_status keel_nand_erase(struct keel_nand *nand, struct keel_nand_addr addr)
{
	struct block *b;
	uint32_t p;
	int worn;

	if (!addr_ok(nand, addr, 0))
		return reject(nand, KEEL_NAND_ERR_ADDR);
	b = block_of(nand, addr);
	worn = nand->geo.endurance && b->erase_count >= nand->geo.endurance;
	b->erase_count++;
	if (b->factory_bad)
		return fail(nand);
	free_pages(b, nand->geo.pages_per_block);
	if (worn || (b->faults & KEEL_NAND_FAULT_ERASE)) {
		/* a partly erased block: nothing in it reads, nothing can be programmed */
		b->faults &= (uint8_t)~KEEL_NAND_FAULT_ERASE;
		if (!ensure_pages(nand, b))
			return reject(nand, KEEL_NAND_ERR_NOMEM);
		for (p = 0; p < nand->geo.pages_per_block; p++)
			b->pages[p] = FAILED;
		b->programmed = nand->geo.pages_per_block;
		return fail(nand);
	}
	b->programmed = 0;
	nand->stats.erases++;
	return KEEL_NAND_OK;
}

uint32_t keel_nand_write_pointer(const struct keel_nand *nand, struct keel_nand_addr addr)
{
	const struct block *b;

	if (!addr_ok(nand, addr, 0))
		return 0;
	b = block_of(nand, addr);
	return b->programmed < nand->geo.pages_per_block ? nand->order[b->programmed]
							   : nand->geo.pages_per_block;
}

uint32_t keel_nand_program_order(const struct keel_nand *nand, uint32_t k)
{
	return k < nand->geo.pages_per_block ? nand->order[k] : nand->geo.pages_per_block;
}

uint32_t keel_nand_erase_count(const struct keel_nand *nand, struct keel_nand_addr addr)
{
	if (!addr_ok(nand, addr, 0))
		return 0;
	return block_of(nand, addr)->erase_count;
}

enum keel_nand_status keel_nand_mark_factory_bad(struct keel_nand *nand, struct keel_nand_addr addr)
{
	struct block *b;

	if (!addr_ok(nand, addr, 0))
		return reject(nand, KEEL_NAND_ERR_ADDR);
	b = block_of(nand, addr);
	free_pages(b, nand->geo.pages_per_block);
	b->programmed = nand->geo.pages_per_block;
	b->factory_bad = 1;
	return KEEL_NAND_OK;
}

enum keel_nand_status keel_nand_inject_fault(struct keel_nand *nand, struct keel_nand_addr addr,
					     enum keel_nand_fault fault)
{
	if (!addr_ok(nand, addr, 0))
		return reject(nand, KEEL_NAND_ERR_ADDR);
	if (fault != KEEL_NAND_FAULT_PROGRAM && fault != KEEL_NAND_FAULT_ERASE)
		return reject(nand, KEEL_NAND_ERR_ARG);
	block_of(nand, addr)->faults |= (uint8_t)fault;
	return KEEL_NAND_OK;
}

struct keel_nand_stats keel_nand_stats(const struct keel_nand *nand)
{
	return nand->stats;
}

const char *keel_nand_status_str(enum keel_nand_status status)
{
	switch (status) {
	case KEEL_NAND_OK:
		return "ok";
	case KEEL_NAND_ERASED:
		return "erased";
	case KEEL_NAND_ERR_ADDR:
		return "address out of range";
	case KEEL_NAND_ERR_NOT_ERASED:
		return "page already programmed";
	case KEEL_NAND_ERR_ORDER:
		return "page out of order";
	case KEEL_NAND_ERR_ARG:
		return "bad argument";
	case KEEL_NAND_ERR_NOMEM:
		return "out of memory";
	case KEEL_NAND_ERR_FAIL:
		return "operation failed (bad block)";
	case KEEL_NAND_ERR_UNCORRECTABLE:
		return "uncorrectable";
	}
	return "unknown";
}
