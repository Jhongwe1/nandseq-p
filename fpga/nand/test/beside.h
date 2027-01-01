// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// The model of a NAND flash in C (cosim/onfi.h) next to the one in Verilog (fpga/nand/nand.v). Both get the same pins, and on every clock cycle both have to
// give the same answer: R/B#, whether DQ is driven, and the byte on it, also when that byte is a wrong one because it is too early or too late to
// sample it. And as long as the model in C has nothing to complain about, `wrong` has to be 0.
#ifndef BESIDE_H
#define BESIDE_H

#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <string>

extern "C" {
#include "onfi.h"
}

// What the chip drives
struct Pins {
    bool cle, ale, we_n, re_n, ce_n, wp_n, power;
    uint8_t dq, dq_en;
    bool operator!=(const Pins &o) const {
        return cle != o.cle || ale != o.ale || we_n != o.we_n || re_n != o.re_n || ce_n != o.ce_n || wp_n != o.wp_n || power != o.power || dq != o.dq || dq_en != o.dq_en;
    }
};
constexpr Pins ALL_LOW = {false, false, false, false, false, false, false, 0, 0};

// The parameters of fpga_nand, if they are not the usual ones
#ifndef SEED
#define SEED 0
#endif
#ifndef T_WB
#define T_WB 110
#define T_R 10000
#define T_PROG 50000
#define T_BERS 100000
#define T_RST 5000
#define T_POR 2000
#endif
#ifndef KEEP_W
#define KEEP_W 3
#endif

class Beside {
  public:
    static constexpr uint32_t PAGE = 528, PAGES = 32, BLOCKS = 65536, KEEP = 1u << KEEP_W;
    static constexpr uint64_t CLK = 25000;      // ps
    struct onfi *flash = nullptr;
    uint64_t cycle = 0, compared = 0, bytes = 0;
    std::string why;                            // the first difference

    Beside() { another(); }
    ~Beside() { onfi_destroy(flash); }

    // Another flash of the same kind
    void another() {
        struct onfi_config c;
        onfi_destroy(flash);
        onfi_config_default(&c);
        c.array.geo.blocks = BLOCKS;
        c.array.seed = SEED;
        c.busy.tWB = T_WB * 1000ull, c.busy.tR = T_R * 1000ull, c.busy.tPROG = T_PROG * 1000ull, c.busy.tBERS = T_BERS * 1000ull;
        c.busy.tRST = T_RST * 1000ull, c.busy.tPOR = T_POR * 1000ull;
        flash = onfi_create(&c);
        if (!flash) abort();
        was_ = ALL_LOW;
        change_ = 0;
        cycle = 0;
    }

    // What the flash in Verilog says, just before the next clock edge
    bool same(bool rb_n, bool q_en, uint8_t q, bool wrong) {
        uint64_t t = (cycle + 1) * CLK - 1;
        if (t >= change_) {
            rb_ = onfi_rb(flash, t);
            drives_ = onfi_dq(flash, t, &dq_);
            change_ = onfi_next_change(flash, t);
        }
        compared++;
        bytes += drives_;
        if (rb_ == rb_n && drives_ == q_en && (!drives_ || dq_ == q) && !(wrong && !onfi_violations(flash))) return true;
        if (why.empty()) {
            char s[200];
            snprintf(s, sizeof s, "clock cycle %" PRIu64 ": R/B# %d, DQ %s%02x in C. R/B# %d, DQ %s%02x%s in Verilog", cycle + 1, rb_, drives_ ? "" : "off ", drives_ ? dq_ : 0,
                     rb_n, q_en ? "" : "off ", q_en ? q : 0, wrong ? ", wrong" : "");
            why = s;
        }
        return false;
    }

    // The clock edge, and what the chip's pins are after it
    void edge(const Pins &p) {
        uint64_t t = ++cycle * CLK;
        if (p != was_) {
            onfi_drive(flash, t, p.cle * ONFI_CLE | p.ale * ONFI_ALE | p.we_n * ONFI_WE_N | p.re_n * ONFI_RE_N | p.ce_n * ONFI_CE_N | p.wp_n * ONFI_WP_N
                       | p.power * ONFI_POWER, p.dq, p.dq_en);
            was_ = p;
            change_ = 0;
        }
    }

    // What the model in C has found wrong with the host, or nothing
    std::string violation() const {
        const struct onfi_violation *v = onfi_violation(flash, 0);
        return v ? std::string(onfi_name_str(v->name)) + ": " + v->what + ", clock cycle " + std::to_string(v->t / CLK) : "";
    }

  private:
    Pins was_ = ALL_LOW;
    uint64_t change_ = 0;                       // until then the answer stays as it is
    bool rb_ = false, drives_ = false;
    uint8_t dq_ = 0;
};

#endif
