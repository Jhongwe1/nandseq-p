/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * xoshiro256** and splitmix64, as in the reference code by David Blackman
 * and Sebastiano Vigna (https://prng.di.unimi.it/, public domain).
 */
#include "keel/rng.h"

static uint64_t rotl(uint64_t x, int k)
{
	return (x << k) | (x >> (64 - k));
}

uint64_t keel_splitmix64(uint64_t *state)
{
	uint64_t z = (*state += 0x9e3779b97f4a7c15u);

	z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9u;
	z = (z ^ (z >> 27)) * 0x94d049bb133111ebu;
	return z ^ (z >> 31);
}

void keel_rng_seed(struct keel_rng *rng, uint64_t seed)
{
	int i;

	/* splitmix64 never gives four zero words, the one state xoshiro must not have */
	for (i = 0; i < 4; i++)
		rng->s[i] = keel_splitmix64(&seed);
}

uint64_t keel_rng_next(struct keel_rng *rng)
{
	uint64_t *s = rng->s;
	uint64_t result = rotl(s[1] * 5, 7) * 9;
	uint64_t t = s[1] << 17;

	s[2] ^= s[0];
	s[3] ^= s[1];
	s[1] ^= s[2];
	s[0] ^= s[3];
	s[2] ^= t;
	s[3] = rotl(s[3], 45);
	return result;
}

uint64_t keel_rng_below(struct keel_rng *rng, uint64_t n)
{
	/* 2^64 mod n: the outputs below it would make the low residues more likely */
	uint64_t threshold = (0 - n) % n;
	uint64_t x;

	do
		x = keel_rng_next(rng);
	while (x < threshold);
	return x % n;
}

int keel_rng_chance(struct keel_rng *rng, uint32_t num, uint32_t den)
{
	if (num >= den)
		return 1;
	return keel_rng_below(rng, den) < num;
}
