/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The cells of a NAND flash, with one operation in flight: what a program or an erase leaves
 * behind when it finishes, and when the power goes half way.
 *
 * Two parts. The cells are raw bits: a program can only clear them, an erase sets them, and a
 * read returns whatever is there, with no opinion. The rules (erase before program, page order
 * in a block, bad blocks, wear) are Keel's NAND model (keel/), which follows every operation and
 * says when the host broke one. A broken rule is reported and the cells still do what cells do.
 *
 * What an interrupted operation leaves is an assumption, not a measurement: each bit that had to
 * change has done so with probability elapsed / total, decided by a hash of the seed and the
 * cell. So the same cut gives the same bits on every machine, and a later cut a superset of them.
 *
 * With `weak` set there are cells that were just changing when the power went. Such a cell is neither
 * 0 nor 1: it reads as one or the other, anew at every read, until its block is erased or a program
 * drives it to 0 for good.
 */
#ifndef COSIM_ARRAY_H
#define COSIM_ARRAY_H

#include <stdint.h>
#include <stdio.h>

#include "geometry.h"

struct array_config {
	struct nand_geometry geo;
	uint32_t programs_per_page;	/* between erases (ONFI parameter page byte 110); 0 means 1 */
	uint32_t endurance;		/* erases a block survives; 0 means unlimited */
	int allow_skips;		/* 1: the page order may leave gaps. ONFI: in order from page 0 */
	uint64_t seed;			/* decides the bits an interrupted operation leaves */
	uint32_t weak;			/* how long a cell is neither 0 nor 1, in 1/10000 of the operation */
};

enum array_op {
	ARRAY_IDLE = 0,
	ARRAY_PROGRAM,
	ARRAY_ERASE,
};

enum array_rule {
	ARRAY_RULE_OK = 0,
	ARRAY_RULE_NOT_ERASED,	/* the page was programmed, or its block's erase was interrupted */
	ARRAY_RULE_ORDER,	/* the page is not the block's next one */
};

struct array;

struct array *array_create(const struct array_config *cfg);	/* NULL: no memory or bad geometry */
void array_destroy(struct array *a);

/* The raw bits of a page, data then spare. */
void array_read(struct array *a, uint32_t block, uint32_t page, uint8_t *buf);

/* The same for a checker, which must not disturb a run: weak cells give what they came to be, always the same. */
void array_look(const struct array *a, uint32_t block, uint32_t page, uint8_t *buf);

/* Starts an operation, which array_finish or array_interrupt ends. A program says whether the host
 * was allowed to; `buf` is copied. */
enum array_rule array_start_program(struct array *a, uint32_t block, uint32_t page, const uint8_t *buf);
void array_start_erase(struct array *a, uint32_t block);

/* The operation in flight ends: returns 0, or 1 when the device reports a failure (a bad block),
 * which leaves it half done. array_will_fail says beforehand which it will be. */
int array_finish(struct array *a);
int array_will_fail(const struct array *a);

/* The operation in flight stops after `elapsed` of its `total` time. With elapsed 0 it never
 * started. total is below 2^40. */
void array_interrupt(struct array *a, uint64_t elapsed, uint64_t total);

enum array_op array_busy_with(const struct array *a);

/* Makes a block bad: from the factory (reads 00h, which is the ONFI marker, and fails every program
 * and erase), or at its next program or erase. */
void array_mark_factory_bad(struct array *a, uint32_t block);
void array_fail_next(struct array *a, uint32_t block, enum array_op op);

uint32_t array_erase_count(const struct array *a, uint32_t block);

/* 1 when the last program of the page did not finish (or its block's last erase): what a perfect
 * checker knows and no host can. */
int array_is_torn(const struct array *a, uint32_t block, uint32_t page);

/* Everything there is to know about the cells, into a file; and back, into an array of the same shape that has nothing in
 * flight. The configuration is not in it. Return 0, or -1. */
int array_save(const struct array *a, FILE *f);
int array_load(struct array *a, FILE *f);

const char *array_rule_str(enum array_rule rule);

#endif /* COSIM_ARRAY_H */
