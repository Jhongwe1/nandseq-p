// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// every_start questions.txt LATE FROM TO, for one_answer.py --every: the chip's RTL (Verilator) runs each question once for each number from FROM to TO - 1 that the clock register TS can have when GO is
// written. CS# stays low for LATE clock cycles then, and the host says nothing more. Which TRACEs come out, and how often? The chip is kept as it is just before GO, and each run begins there.
#include "Vtt_um_jhongwe1_nandseq.h"
#include "Vtt_um_jhongwe1_nandseq___024root.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <vector>
#define OF_THE_CHIP(x) tt_um_jhongwe1_nandseq__DOT__##x
#define TS OF_THE_CHIP(core__DOT__ts_q)
#define RUN OF_THE_CHIP(dp__DOT__g_buf__DOT__run)
#define TRACE OF_THE_CHIP(dp__DOT__g_buf__DOT__trace_q)
#define MEM OF_THE_CHIP(dp__DOT__g_buf__DOT__g_mem__DOT__sram__DOT__ram__DOT__mem)

static Vtt_um_jhongwe1_nandseq chip;

static void clocks(int n, unsigned pins) {
    for (chip.ui_in = pins; n--;) {
        chip.clk = 0, chip.uio_in = chip.uio_out & chip.uio_oe, chip.eval();
        chip.clk = 1, chip.eval();
    }
}

int main(int argc, char **argv) {
    FILE *f = argc == 5 ? fopen(argv[1], "r") : nullptr;
    if (!f) return 1;
    const int late = atoi(argv[2]);
    const unsigned from = strtoul(argv[3], nullptr, 10), to = strtoul(argv[4], nullptr, 10);
    const unsigned long long go = 0x03b100010000;
    static char name[64], image[8193];
    auto *all = chip.rootp;
    std::vector<char> kept(sizeof *all);
    chip.ena = 1;
    while (fscanf(f, "%63s %*s %8192s", name, image) == 2) {
        chip.rst_n = 0, clocks(4, 4), chip.rst_n = 1;
        for (int k = 0; k < 1024; k++) sscanf(image + 8 * k, "%8x", &all->MEM[k]);
        clocks(8, 4), clocks(8, 0);
        for (int k = 47; k >= 0; k--) clocks(4, (go >> k & 1) << 1), clocks(4, (go >> k & 1) << 1 | 1);
        memcpy(kept.data(), (void *)all, kept.size());
        std::map<unsigned, unsigned> said, first;
        unsigned never = 0;
        for (unsigned ts = from; ts < to; ts++) {
            memcpy((void *)all, kept.data(), kept.size());
            all->TS = ts, clocks(1, 0);                         // GO is written
            int n = 1;
            for (; all->RUN && n < 70000; n++) clocks(1, n < late ? 0 : 4);
            if (n == 1 || n == 70000) { never++; continue; }
            if (!said[all->TRACE]++) first[all->TRACE] = ts;
        }
        printf("%s %zu %u", name, said.size(), never);
        for (auto &s : said) printf(" %08x:%u:%u", s.first, s.second, first[s.first]);
        printf("\n"), fflush(stdout);
    }
}
