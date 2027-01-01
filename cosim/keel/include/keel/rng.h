/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * Keel's random numbers: xoshiro256** (Blackman and Vigna), seeded through
 * splitmix64. Not libc rand(), whose output differs between C libraries:
 * a simulated run must replay the same way on every platform from its seed.
 * Not for cryptography.
 */
#ifndef KEEL_RNG_H
#define KEEL_RNG_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

struct keel_rng {
	uint64_t s[4];
};

/* splitmix64: advances *state and returns the next output. */
uint64_t keel_splitmix64(uint64_t *state);

/* Seeds the generator from one 64-bit seed, through splitmix64 (any seed is fine, 0 too). */
void keel_rng_seed(struct keel_rng *rng, uint64_t seed);

/* The next 64 random bits. */
uint64_t keel_rng_next(struct keel_rng *rng);

/* Uniform in [0, n), without modulo bias; n must not be 0. */
uint64_t keel_rng_below(struct keel_rng *rng, uint64_t n);

/* 1 with probability num / den, else 0 (den must not be 0; num >= den gives 1). */
int keel_rng_chance(struct keel_rng *rng, uint32_t num, uint32_t den);

#ifdef __cplusplus
}
#endif

#endif /* KEEL_RNG_H */
