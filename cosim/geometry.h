/*
 * Copyright (c) 2026 Chung-Wei Lan
 * SPDX-License-Identifier: Apache-2.0
 *
 * The shape of a NAND chip. The model is built from one; the host side fills its own from the
 * chip's parameter page (nand_probe) or is told.
 */
#ifndef COSIM_GEOMETRY_H
#define COSIM_GEOMETRY_H

#include <stdint.h>

struct nand_geometry {
	uint32_t page_size;	/* data bytes in a page */
	uint32_t spare_size;	/* bytes after them, in the same page */
	uint32_t pages_per_block;
	uint32_t blocks;
};

/* Every page of the model and of the host's buffers: data, then spare. */
static inline uint32_t nand_page_bytes(const struct nand_geometry *g)
{
	return g->page_size + g->spare_size;
}

#endif /* COSIM_GEOMETRY_H */
