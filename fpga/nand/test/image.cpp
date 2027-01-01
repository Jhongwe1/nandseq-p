// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// image QUESTIONS NAME ANSWER: an experiment of questions.txt on the chip's RTL with the flash of nand.v on its pins, as on the FPGA. The model in C (cosim/onfi.c) gets the same pins, and
// has to give the same answer on every clock cycle (beside.h). The host is the one of cosim/host.c: it writes the image into the chip's memory, says GO, waits
// for the end, and writes TRACE and the results into the file ANSWER, as they are in answers.txt.
#include <cstring>
#include <ctime>
#include <fstream>
#include <sstream>
#include <vector>

#include "Vboth.h"
#include "beside.h"
#include "verilated.h"

double sc_time_stamp() { return 0; }

extern "C" {
#include "host.h"
}

struct Wrong { std::string what; };

static bool goes_on;                            // the flash in Verilog has a mistake, and it is known. The comparison with the one in C only counts

struct Board {
    VerilatedContext context;
    Vboth v{&context};
    Beside c;
    uint64_t ran = 0;                           // clock cycles on which the script ran
    uint32_t cuts = 0, kept = 0;
    uint64_t others = 0;                        // and on which the two flashes said something else
    bool tells;

    explicit Board(bool tells) : tells(tells) {
        v.clk = 0, v.rst_n = 0, v.host = HOST_CS_N, v.fresh = 1;
        v.eval();
        for (int i = 0; i < 4; i++) v.clk = 1, v.eval(), v.clk = 0, v.eval();
        v.fresh = 0;
        v.eval();
    }
    void cycle() {
        if (!c.same(v.rb_n, v.q_en, v.q, v.wrong)) {
            if (!goes_on) throw Wrong{c.why};
            others++;
        }
        ran += v.runs;
        v.clk = 1;
        v.eval();
        v.clk = 0;
        v.eval();
        unsigned u = v.uo;
        c.edge({bool(u & 1), bool(u >> 1 & 1), bool(u >> 2 & 1), bool(u >> 3 & 1), bool(u >> 4 & 1), bool(u >> 5 & 1), bool(v.power), v.out, v.oe});
        if (onfi_cuts(c.flash) != cuts) forget();
    }
    // A page needs half a kilobyte of this computer's memory, and there may be a million. The flash in Verilog has forgotten all but the last eight blocks, and here it
    // becomes the same
    void forget() {
        cuts = onfi_cuts(c.flash);
        for (uint32_t block = onfi_last_cut(c.flash)->block; kept + 2 * Beside::KEEP < block; kept++) {
            array_start_erase(onfi_array(c.flash), kept);
            array_finish(onfi_array(c.flash));
        }
        if (tells && cuts % 10000 == 0) printf("%u power cuts, %" PRIu64 " clock cycles\n", cuts, ran), fflush(stdout);
    }
    static void drive(void *ctx, unsigned pins) {
        Board *b = static_cast<Board *>(ctx);
        b->v.host = pins & 7, b->v.rst_n = !!(pins & HOST_RST_N);
        b->v.eval();
    }
    static int miso(void *ctx) { return static_cast<Board *>(ctx)->v.miso; }
    static void wait(void *ctx, uint32_t cycles) { while (cycles--) static_cast<Board *>(ctx)->cycle(); }
};

int main(int argc, char **argv) {
    if ((goes_on = argc == 5 && std::string(argv[4]) == "wrong-flash")) argc--;
    std::ifstream file(argc == 4 ? argv[1] : "");
    std::string line, name, image, who;
    std::vector<uint32_t> words;
    unsigned at = 0, n = 0;
    double ms = 0;
    while (name != (argc == 4 ? argv[2] : "") && std::getline(file, line)) std::istringstream(line) >> name >> ms >> image >> who >> at >> n;
    if (!file || argc != 4) return fprintf(stderr, "image QUESTIONS NAME ANSWER [wrong-flash]\n"), 2;
    for (size_t i = 0; i < image.size(); i += 8) words.push_back(uint32_t(strtoul(image.substr(i, 8).c_str(), nullptr, 16)));

    Board *b = new Board(ms > 1000);
    struct host h;
    struct host_port port = {b, Board::drive, Board::miso, Board::wait};
    try {
        host_init(&h, &port);
        host_buf_write(&h, 0, words.data(), words.size());
        host_script_go(&h, 0);
        uint64_t start = b->c.cycle;
        clock_t began = clock();
        host_wait(&h, 1000);
        while (host_script_runs(&h)) host_wait(&h, 100000);
        double seconds = double(clock() - began) / CLOCKS_PER_SEC;
        std::vector<uint32_t> results(n);
        uint32_t trace = host_read_reg(&h, REG_TRACE), status = host_read_reg(&h, REG_DP_STATUS);
        host_buf_read(&h, uint16_t(at), results.data(), n);
        printf("%s: TRACE %08x after %" PRIu64 " clock cycles and %u power cuts. The two flashes gave the same answer on %" PRIu64 " of %" PRIu64 " clock cycles, and on %" PRIu64
               " they drove DQ. %.2f million clock cycles a second\n", name.c_str(), trace, b->ran, onfi_cuts(b->c.flash), b->c.compared - b->others, b->c.compared, b->c.bytes,
               double(b->c.cycle - start) / seconds / 1e6);
        if (onfi_violations(b->c.flash)) throw Wrong{"the chip has done something wrong: " + b->c.violation()};
        if (b->v.wrong) throw Wrong{"`wrong` is set"};
        if (status & 0x300) throw Wrong{"a WAIT of the script has run out of time, or it has a word that is no command"};
        FILE *answer = fopen(argv[3], "w");
        if (!answer) throw Wrong{std::string("no file ") + argv[3]};
        fprintf(answer, "%s %" PRIu64 " %08x ", name.c_str(), b->ran, trace);
        for (uint32_t r : results) fprintf(answer, "%08x", r);
        fprintf(answer, "\n");
        fclose(answer);
    } catch (Wrong &w) {
        printf("%s\n", w.what.c_str());
        return 1;
    }
    return 0;
}
