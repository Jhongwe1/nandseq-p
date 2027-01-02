// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// ask_the_rtl questions.txt [LATER] > answers.txt: what play.py does with a board, with nothing but the chip's RTL (Verilator) and its SPI port. So it says what a board
// should answer, also one with a mistake in its chip. LATER clock cycles more between the reset and the image, and between two looks whether the script has ended: for
// another clock, and another host. Behind each answer: after how many clock cycles the host knew that the script has ended. What the chip drives on uio comes back to it, as in top.v when nobody has its pins.
#include "Vtt_um_jhongwe1_nandseq.h"
#include <cstdio>
#include <cstdlib>
#include <string>

static Vtt_um_jhongwe1_nandseq chip;
static unsigned long long cycles;

static void clocks(int n) {
    while (n--) {
        chip.clk = 0, chip.uio_in = chip.uio_out & chip.uio_oe, chip.eval();
        chip.clk = 1, chip.eval();
        cycles++;
    }
}

static unsigned byte(unsigned out, int half) {              // mode 0; MISO is read when SCK goes up
    unsigned in = 0;
    for (int k = 7; k >= 0; k--) {
        chip.ui_in = (out >> k & 1) << 1, clocks(half);
        in = in << 1 | (chip.uo_out >> 7 & 1);
        chip.ui_in |= 1, clocks(half);
    }
    chip.ui_in &= 2;
    return in;
}

static unsigned frame(const char *hex, int half, int late = 4) {        // the last four bytes of the answer. CS# goes high so many clock cycles after the last bit
    unsigned last = 0;
    chip.ui_in = 0, clocks(8);
    for (; hex[0] && hex[1]; hex += 2) {
        const char two[3] = {hex[0], hex[1], 0};
        last = last << 8 | byte(strtoul(two, nullptr, 16), half);
    }
    clocks(late), chip.ui_in = 4, clocks(8);
    return last;
}

int main(int argc, char **argv) {
    FILE *f = argc >= 2 ? fopen(argv[1], "r") : nullptr;
    static char name[64], image[8193];
    double ms;
    int later = argc > 2 ? atoi(argv[2]) : 0;
    if (!f) return 1;
    chip.ena = 1, chip.ui_in = 4;
    while (fscanf(f, "%63s %lf %8192s", name, &ms, image) == 3) {
        chip.rst_n = 0, clocks(8), chip.rst_n = 1, clocks(16 + later);
        frame((std::string("090000") + image).c_str(), 2);
        frame("03b100010000", 4, 338);                       // the script runs already, and text_host.v waits for the end of the line: a program can see that
        unsigned long long begin = cycles, end = cycles + (unsigned long long)(ms * 40000) + 8000;
        clocks(4000);                                        // and the computer next to the board needs 0.1 ms until it asks for the first time
        while (frame("07b100000000", 4) & 0x10000 && cycles < end) clocks(later);
        unsigned long long ran = cycles - begin;
        if (cycles < end) printf("%s 1 %08x %llu\n", name, frame("07be00000000", 4), ran);
        else              printf("%s 1 busy %llu\n", name, ran);
        fflush(stdout);
    }
    fprintf(stderr, "%llu clock cycles\n", cycles);
}
