/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * An ONFI NAND flash at its pins: the asynchronous (SDR) interface, x8, one LUN, with every timing
 * the host must meet checked on every edge.
 *
 * Whoever drives the NAND reports each change of its pins with the time (onfi_drive), and asks what
 * the NAND drives (onfi_rb, onfi_dq) and when that changes next by itself (onfi_next_change).
 * Nothing here knows about a clock or a simulator. Times are in picoseconds, so a pin's delay does
 * not have to be a whole nanosecond.
 *
 * Timing is ONFI 2.2 (section 4.2.2, Table 22), mode 0 unless the caller changes the table; tADL
 * is 400 ns as ONFI 4.0 changed it. Every mandatory command of ONFI 2.2 Table 40 is there:
 *   FFh reset, 90h read ID, ECh parameter page, 70h status, 00h-30h read, 05h-E0h change read
 *   column, 80h-10h program, 85h change write column, 60h-D0h erase; and 00h alone, which goes
 *   back from status to data (5.14).
 *
 * A violation is recorded and the NAND goes on as if the host had been in time. The cells are in
 * array.h; what a power cut leaves in them is an assumption, described there.
 */
#ifndef COSIM_ONFI_H
#define COSIM_ONFI_H

#include <stdint.h>

#include "array.h"

/* The pins the host drives, as levels. In this order the first six are uo_out[5:0]. */
enum onfi_pin {
	ONFI_CLE = 1 << 0,
	ONFI_ALE = 1 << 1,
	ONFI_WE_N = 1 << 2,
	ONFI_RE_N = 1 << 3,
	ONFI_CE_N = 1 << 4,
	ONFI_WP_N = 1 << 5,
	ONFI_POWER = 1 << 6,	/* the supply is on */
};

/*
 * Every timing parameter of the interface: name, timing mode 0 in ns, what it is.
 * The host must meet the first list; each is checked. tCCS is from the parameter page.
 */
#define ONFI_HOST_TIMES(X)                                                      \
	X(tADL, 400, "last address WE# high to first data WE# high")            \
	X(tALH, 20, "WE# high to ALE change")                                   \
	X(tALS, 50, "ALE change to WE# high")                                   \
	X(tAR, 25, "ALE low to RE# low")                                        \
	X(tCCS, 500, "change column to data")                                   \
	X(tCH, 20, "WE# high to CE# high")                                      \
	X(tCLH, 20, "WE# high to CLE change")                                   \
	X(tCLR, 20, "CLE low to RE# low")                                       \
	X(tCLS, 50, "CLE change to WE# high")                                   \
	X(tCS, 70, "CE# low to WE# high")                                       \
	X(tDH, 20, "WE# high to DQ change")                                     \
	X(tDS, 40, "DQ change to WE# high")                                     \
	X(tIR, 10, "DQ released to RE# low")                                    \
	X(tRC, 100, "RE# low to RE# low")                                       \
	X(tREH, 30, "RE# high")                                                 \
	X(tRHW, 200, "RE# high to WE# low")                                     \
	X(tRP, 50, "RE# low")                                                   \
	X(tRR, 40, "ready to RE# low, for data")                                \
	X(tWC, 100, "WE# low to WE# low")                                       \
	X(tWH, 30, "WE# high")                                                  \
	X(tWHR, 120, "WE# high to RE# low")                                     \
	X(tWP, 50, "WE# low")                                                   \
	X(tWW, 100, "WP# change to WE# low")

/* The NAND meets the second list. It takes as long as it may. */
#define ONFI_NAND_TIMES(X)                                                      \
	X(tCEA, 100, "CE# low to data")                                         \
	X(tCHZ, 100, "CE# high to DQ released")                                 \
	X(tCOH, 0, "CE# high, data still valid")                                \
	X(tREA, 40, "RE# low to data")                                          \
	X(tRHOH, 0, "RE# high, data still valid")                               \
	X(tRHZ, 200, "RE# high to DQ released")

/* What a violation can name: a host timing, or one of the rules after them. */
enum onfi_name {
#define ONFI_ENUM(name, ns, what) ONFI_##name,
	ONFI_HOST_TIMES(ONFI_ENUM)
	ONFI_NHOST,
	ONFI_BEFORE_NAND_TIMES = ONFI_NHOST - 1,
	ONFI_NAND_TIMES(ONFI_ENUM)
	ONFI_NTIMES,
#undef ONFI_ENUM
	ONFI_PROTOCOL = ONFI_NTIMES,	/* a cycle or command the NAND cannot make sense of */
	ONFI_BUS_CONFLICT,		/* the host and the NAND drive DQ at the same time */
	ONFI_NO_SUPPLY,			/* a pin is high while the NAND has no supply */
	ONFI_ARRAY,			/* a program the array does not allow (array.h) */
	ONFI_NNAMES,
};

struct onfi_busy {
	uint64_t tR, tPROG, tBERS, tRST;
	uint64_t tPOR;			/* power on until ready; ONFI allows 1 ms */
	uint64_t tWB;			/* WE# high to busy; ONFI allows 200 ns */
};

struct onfi_config {
	struct array_config array;
	uint64_t time[ONFI_NTIMES];	/* ps */
	struct onfi_busy busy;		/* ps */
	uint8_t id[4];			/* READ ID 00h: manufacturer, device, and two more */
	uint8_t row_cycles;		/* in every address: 1 to 3 (parameter page byte 101); 0 means 3 */
	/* No pin may be higher than the supply (2.10, Table 8: + 0.3 V): current gets in through it and keeps the NAND alive, so
	 * that it has not lost its power at all. So from `off_low` after the supply goes until `on_low` after it is back, which
	 * is how long it may take to come up, every pin that the host drives has to be low. Until it is up the NAND hears
	 * nothing. In ps; ONFI_ANY_TIME and 0 turn this off. */
	uint64_t off_low, on_low;
#define ONFI_ANY_TIME	((uint64_t)1 << 62)
};

/* Timing mode 0, short busy times, and 1,024 pages of 512 + 16 bytes in blocks of 32. */
void onfi_config_default(struct onfi_config *cfg);

struct onfi_violation {
	uint64_t t;
	enum onfi_name name;
	uint64_t took, need;		/* ps, for a timing */
	const char *what;
};

/* Every time the power went off, and where that left the operation in flight. */
struct onfi_cut {
	uint64_t t;
	uint64_t since_confirm;		/* from the WE# rising edge of its 10h or D0h */
	enum array_op op;		/* ARRAY_IDLE: nothing was in flight */
	uint32_t block, page;
	uint64_t elapsed, total;	/* of the busy time; elapsed 0: the array had not started */
	uint64_t off_for;		/* until the power came back; 0 while it has not */
};

struct onfi;

struct onfi *onfi_create(const struct onfi_config *cfg);
void onfi_destroy(struct onfi *n);

/* The host's pins from time t on: levels (enum onfi_pin), and the byte it drives on the DQ pins
 * that dq_oe names. Time never goes back. The NAND is off until the first call with ONFI_POWER, and
 * takes the levels it finds then, and after every power cut, as they are: only changes are edges. */
void onfi_drive(struct onfi *n, uint64_t t, unsigned pins, uint8_t dq, uint8_t dq_oe);

/* What the NAND drives at t, which is not before the last onfi_drive: R/B# (0 busy; and 0 without a supply, where its
 * pull-up is), and DQ. onfi_dq returns 0 when DQ is released. Outside the time a byte is valid it drives a wrong one. */
int onfi_rb(const struct onfi *n, uint64_t t);
int onfi_dq(const struct onfi *n, uint64_t t, uint8_t *dq);

/* The first time after t when one of those changes by itself; UINT64_MAX when none will. */
uint64_t onfi_next_change(const struct onfi *n, uint64_t t);

/* Violations: how many, and the first ONFI_KEPT of them. */
#define ONFI_KEPT 64
uint32_t onfi_violations(const struct onfi *n);
const struct onfi_violation *onfi_violation(const struct onfi *n, uint32_t i);
void onfi_clear_violations(struct onfi *n);
const char *onfi_name_str(enum onfi_name name);

/* The shortest time seen so far for a host timing (ps); UINT64_MAX when it never came up. */
uint64_t onfi_tightest(const struct onfi *n, enum onfi_name name);

uint32_t onfi_cuts(const struct onfi *n);
const struct onfi_cut *onfi_last_cut(const struct onfi *n);

/* For whoever checks the result, not for the host: the cells, and the parameter page (256 bytes). An operation that is
 * over by some time gets into the cells when the pins change after it, or when somebody says that it is so late. */
struct array *onfi_array(struct onfi *n);
void onfi_settle(struct onfi *n, uint64_t t);
const uint8_t *onfi_parameter_page(const struct onfi *n);

/* The parameter page's CRC-16 (ONFI 2.2 section 5.7.1.47). */
uint16_t onfi_crc16(const uint8_t *data, uint32_t len);

#endif /* COSIM_ONFI_H */
