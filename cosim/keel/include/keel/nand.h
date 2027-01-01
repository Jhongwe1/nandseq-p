/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * Keel NAND model, v1: the flash array the firmware runs against in
 * simulation (layer L0). It enforces the rules real NAND enforces and
 * reports every violation as a status, never silently:
 *
 *   - a page can be programmed only when its block is erased up to it;
 *   - the pages of a block are programmed in the device's program order,
 *     which depends on the bits per cell and on the programming scheme
 *     (SLC, one-pass TLC/QLC, staggered MLC/TLC, two-pass QLC);
 *   - every address field must be inside the geometry;
 *   - a bad block fails: factory bad blocks from the start (with the ONFI
 *     marker), grown bad blocks when a fault is injected or a block wears out.
 *
 * Reads of an erased page return all 0xFF and KEEL_NAND_ERASED. The model
 * is deterministic: no clocks, no randomness; faults happen only where the
 * caller injects them. Power-loss faults (interrupted program and erase) come
 * next (docs/invariants.md, invariant 4; M0 milestone).
 */
#ifndef KEEL_NAND_H
#define KEEL_NAND_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Program order of the pages of a block. Page p holds bit `p % bits_per_cell`
 * (0 = the lower page) of the cells on word line `p / bits_per_cell`.
 */
enum keel_nand_order {
	/* Pages 0, 1, 2, ...: SLC, and one-pass ("full sequence") TLC and QLC,
	 * which program all pages of a word line at once, word line by word line. */
	KEEL_NAND_ORDER_SEQUENTIAL = 0,
	/* Bit k of word line n after bit k - 1 of word line n + 1: the classic
	 * MLC order (lower 0, lower 1, upper 0, lower 2, upper 1, ...) and its
	 * TLC form. Pages are sorted by word line + bit, then by bit. */
	KEEL_NAND_ORDER_STAGGERED,
	/* Two passes per word line: the first pass (first_pass_pages lower pages)
	 * of word line n + 1 before the second pass (the other pages) of word
	 * line n. QLC 8-16 is first_pass_pages = 2. */
	KEEL_NAND_ORDER_TWO_PASS,
};

struct keel_nand_geometry {
	uint32_t channels;
	uint32_t dies_per_channel;
	uint32_t planes_per_die;
	uint32_t blocks_per_plane;
	uint32_t pages_per_block;
	uint32_t page_size;	/* data bytes per page */
	uint32_t oob_size;	/* spare (out-of-band) bytes per page */
	/* v1. All zero gives v0: SLC, pages in order, no wear-out. */
	uint32_t bits_per_cell;		/* 1 SLC, 2 MLC, 3 TLC, 4 QLC; 0 means 1 */
	enum keel_nand_order order;
	uint32_t first_pass_pages;	/* KEEL_NAND_ORDER_TWO_PASS: 1 to bits_per_cell - 1 */
	uint32_t endurance;		/* erases a block survives; 0 means unlimited */
};

struct keel_nand_addr {
	uint32_t ch;
	uint32_t die;
	uint32_t plane;
	uint32_t block;
	uint32_t page;
};

enum keel_nand_status {
	KEEL_NAND_OK = 0,
	KEEL_NAND_ERASED,		/* read of an erased page: data and OOB are all 0xFF */
	KEEL_NAND_ERR_ADDR,		/* an address field is outside the geometry */
	KEEL_NAND_ERR_NOT_ERASED,	/* program of a page that was already programmed */
	KEEL_NAND_ERR_ORDER,		/* program of a page before its turn in the program order */
	KEEL_NAND_ERR_ARG,		/* a NULL buffer where one is required */
	KEEL_NAND_ERR_NOMEM,
	KEEL_NAND_ERR_FAIL,		/* the program or erase failed (the status FAIL bit): a bad block */
	KEEL_NAND_ERR_UNCORRECTABLE,	/* read of a page whose program, or whose block's erase, failed */
};

enum keel_nand_fault {
	KEEL_NAND_FAULT_PROGRAM = 1,	/* the next program of the block fails */
	KEEL_NAND_FAULT_ERASE = 2,	/* the next erase of the block fails */
};

struct keel_nand_stats {
	uint64_t reads;
	uint64_t programs;
	uint64_t erases;
	uint64_t rejected;		/* operations refused before they ran (ERR_ADDR, _ORDER, ...) */
	uint64_t failures;		/* operations that ran and failed (ERR_FAIL) */
};

struct keel_nand;

/* Returns NULL if the geometry has a zero field, is too large, or its cell settings do not fit:
 * bits_per_cell above 4, pages_per_block not a multiple of it, an unknown order, or a two-pass
 * split outside 1 to bits_per_cell - 1. */
struct keel_nand *keel_nand_create(const struct keel_nand_geometry *geo);
void keel_nand_destroy(struct keel_nand *nand);

const struct keel_nand_geometry *keel_nand_geometry(const struct keel_nand *nand);

/* data: page_size bytes; oob: oob_size bytes; either may be NULL on read. */
enum keel_nand_status keel_nand_read(struct keel_nand *nand, struct keel_nand_addr addr,
				     void *data, void *oob);

/* data and oob are required (a program always writes the whole page). */
enum keel_nand_status keel_nand_program(struct keel_nand *nand, struct keel_nand_addr addr,
					const void *data, const void *oob);

/* Erases the block that holds addr; addr.page is ignored. */
enum keel_nand_status keel_nand_erase(struct keel_nand *nand, struct keel_nand_addr addr);

/* Next page to program in the block that holds addr (pages_per_block when full). */
uint32_t keel_nand_write_pointer(const struct keel_nand *nand, struct keel_nand_addr addr);

/* The k-th page of every block's program order, k < pages_per_block. */
uint32_t keel_nand_program_order(const struct keel_nand *nand, uint32_t k);

/* Erases issued to the block that holds addr, failed ones included. */
uint32_t keel_nand_erase_count(const struct keel_nand *nand, struct keel_nand_addr addr);

/* Makes the block that holds addr a factory bad block, as shipped: every page reads 00h (the
 * ONFI bad block marker is a 00h in the first spare byte), and every program and erase fails. */
enum keel_nand_status keel_nand_mark_factory_bad(struct keel_nand *nand, struct keel_nand_addr addr);

/* Fault injection: the next program or erase (see enum keel_nand_fault) of the block that holds
 * addr fails with KEEL_NAND_ERR_FAIL, as on a block going bad in use. A failed program uses up
 * its page, which then reads KEEL_NAND_ERR_UNCORRECTABLE. A failed erase leaves every page of
 * the block uncorrectable and the block full, until an erase succeeds. */
enum keel_nand_status keel_nand_inject_fault(struct keel_nand *nand, struct keel_nand_addr addr,
					     enum keel_nand_fault fault);

struct keel_nand_stats keel_nand_stats(const struct keel_nand *nand);

const char *keel_nand_status_str(enum keel_nand_status status);

#ifdef __cplusplus
}
#endif

#endif /* KEEL_NAND_H */
