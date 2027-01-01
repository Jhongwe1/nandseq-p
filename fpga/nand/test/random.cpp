// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// random [FIRST [FLASHES]]: a host that does everything a host may do to a NAND flash, in any order and with any timing that ONFI allows, and takes its power
// away or resets it at any moment. The flash in Verilog (nand.v) has to give the same answer as the model in C on every clock cycle (beside.h). Each
// number from FIRST on is another flash and another host. Then a list of things that the flash in Verilog cannot do, or nobody may do: `wrong` has to say so.
#include <algorithm>
#include <array>
#include <functional>
#include <map>
#include <vector>

#include "Vflash.h"
#include "beside.h"
#include "verilated.h"

double sc_time_stamp() { return 0; }

extern "C" {
#include "keel/rng.h"
}

struct Off {};                                  // the power has gone in the middle of something
struct Different {};

class Host {
  public:
    Beside c;
    VerilatedContext context;
    Vflash v{&context};
    Pins p = ALL_LOW;
    struct keel_rng rng;
    bool compare = true, ready = false;
    int64_t cut_in = -1;                        // the power goes in so many clock cycles
    std::map<std::string, uint64_t> seen;
    std::vector<std::string> said;              // what went on, for whoever looks for a mistake
    void say(const std::string &s) { said.push_back("  " + std::to_string(c.cycle) + " " + s); }

    explicit Host(uint64_t seed) {
        keel_rng_seed(&rng, seed);
        v.clk = 0, v.fresh = 1;
        put();
        for (int i = 0; i < 4; i++) v.clk = 1, v.eval(), v.clk = 0, v.eval();
        v.fresh = 0;
        v.eval();
    }

    // ------------------------------------------------------------ chance
    uint32_t below(uint32_t n) { return uint32_t(keel_rng_below(&rng, n)); }
    uint32_t from_to(uint32_t a, uint32_t b) { return a + below(b - a + 1); }
    bool chance(uint32_t percent) { return below(100) < percent; }
    // Mostly as fast as it goes, sometimes a little slower, and now and then a lot
    uint32_t slack() { return chance(70) ? 0 : chance(90) ? from_to(1, 3) : from_to(4, 40); }

    // ------------------------------------------------------------ time
    int64_t now() const { return int64_t(c.cycle); }
    void put() {
        v.cle = p.cle, v.ale = p.ale, v.we_n = p.we_n, v.re_n = p.re_n, v.ce_n = p.ce_n, v.wp_n = p.wp_n, v.power = p.power, v.dq = p.dq, v.dq_en = p.dq_en;
        v.eval();
    }
    // One clock cycle. The pins are as in `p` from its edge on
    void step() {
        if (compare && !c.same(v.rb_n, v.q_en, v.q, v.wrong)) throw Different{};
        ready = v.rb_n;
        v.clk = 1;
        v.eval();
        bool goes = cut_in == 0 && p.power;
        if (cut_in >= 0) cut_in--;
        if (goes) p.power = false;
        v.clk = 0;
        put();
        c.edge(p);
        if (goes) {
            say("the power goes");
            throw Off{};
        }
    }
    void wait(int64_t n) { while (n-- > 0) step(); }
    void until(int64_t t) { while (now() < t) step(); }

    // ------------------------------------------------------------ one cycle on the bus. All times in clock cycles of 25 ns, as short as mode 0 allows
    int64_t we_fall = -99, we_rise = -99, re_fall = -99, re_rise = -99, ce_fall = -99, ce_rise = -99, wp_move = -99, last_address = -99, release = -99, low = -99;
    enum What { COMMAND, ADDRESS, DATA };

    void write(What what, uint8_t byte, int64_t not_before = -99) {
        int64_t first = std::max({now() + 1, we_rise + 1}), free = std::max({first, re_rise + 9, std::min(ce_rise + 5, re_rise + 9)});
        int64_t fall = std::max({now() + 1, we_rise + 2, we_fall + 4, re_rise + 8, wp_move + 4}) + slack(), cle, ale, dq, rise;
        if (!p.re_n) throw std::string("a mistake in this test: RE# is low");
        cle = first + below(uint32_t(std::max<int64_t>(fall - first, 0)) + 2);
        ale = first + below(uint32_t(std::max<int64_t>(fall - first, 0)) + 2);
        dq = free + below(uint32_t(std::max<int64_t>(fall - free, 0)) + 2);
        if (chance(50)) cle = ale = dq = fall = std::max(fall, free);             // as programs/onfi.pio does it
        rise = std::max({fall + 2, cle + 2, ale + 2, dq + 2, ce_fall + 3, not_before});
        if (what == DATA) rise = std::max(rise, last_address + 16);
        rise += slack();
        while (now() < rise) {
            int64_t t = now() + 1;
            if (t == cle) p.cle = what == COMMAND;
            if (t == ale) p.ale = what == ADDRESS;
            if (t == dq) p.dq = byte, p.dq_en = 0xFF;
            if (t == fall) p.we_n = false;
            if (t == rise) p.we_n = true;
            step();
        }
        we_fall = fall, we_rise = rise;
        if (what == ADDRESS) last_address = rise;
        if (what == DATA) return;
        char text[20];
        snprintf(text, sizeof text, "%s %02x", what == COMMAND ? "command" : "address", byte);
        say(text);
    }
    void command(uint8_t c, int64_t not_before = -99) { write(COMMAND, c, not_before); }
    void row(uint32_t block, uint32_t page) {
        uint32_t r = block * 32 + page;
        for (int i = 0; i < 3; i++) write(ADDRESS, uint8_t(r >> 8 * i));
    }
    void column(uint32_t at) { write(ADDRESS, uint8_t(at)), write(ADDRESS, uint8_t(at >> 8)); }

    // DQ, CLE and ALE as the flash wants them while RE# moves
    void let_go() {
        until(we_rise + int64_t(slack()));
        p.cle = p.ale = false, p.dq_en = 0;
        if (chance(50)) p.dq = uint8_t(below(256));
        step();
        release = now();
    }
    void read_one() {
        int64_t fall = std::max({now() + 1, we_rise + 5, release + 1, re_rise + 2, re_fall + 4}) + slack();
        until(fall - 1);
        p.re_n = false;
        step();
        re_fall = now();
        until(re_fall + 1 + slack());
        p.re_n = true;
        step();
        re_rise = now();
    }
    // The same with CE#: RE# stays low. So the first byte comes 100 ns after CE#, and not 40 after RE#
    void read_with_ce(uint32_t n) {
        until(std::max({we_rise + 5, release + 1, re_rise + 2, re_fall + 4}) + slack());
        p.ce_n = true, step(), ce_rise = now();
        until(ce_rise + slack());
        p.re_n = false, step(), re_fall = now();
        while (n--) {
            until(std::max(ce_rise, ce_fall + 3) + slack());
            p.ce_n = false, step(), ce_fall = now();
            until(ce_fall + from_to(0, 8));
            p.ce_n = true, step(), ce_rise = now();
        }
        until(re_fall + 1 + slack());
        p.re_n = true, step(), re_rise = now();
        until(ce_rise + slack());
        p.ce_n = false, step(), ce_fall = now();
    }

    // Until R/B# has been low and is high again, as the chip sees it
    void wait_ready() {
        int64_t from = now();
        wait(5);                                // a reset in the middle of something: R/B# goes high for a moment
        while (ready) { if (step(), now() - from > 20) throw std::string("R/B# does not go low"); }
        while (!ready) { if (step(), now() - from > 50000) throw std::string("R/B# does not go high"); }
        wait(1 + slack());
    }

    // ------------------------------------------------------------ the supply
    void supply() {
        p.power = true, step();
        int64_t on = now();
        until(on + 1999 + slack());
        p.ce_n = true, step(), ce_rise = now();
        wait(slack());
        if (chance(50)) p.we_n = p.re_n = true;
        else if (chance(50)) p.we_n = true, step(), p.re_n = true;
        else p.re_n = true, step(), p.we_n = true;
        step();
        wait(slack());
        p.wp_n = true;
        if (chance(50)) step(), wp_move = now();
        wait(slack());
        p.ce_n = false, step(), ce_fall = now();
        wp_move = now();
        we_fall = we_rise = re_fall = re_rise = last_address = release = now() - 1;
    }
    // After the power has gone every pin goes low, 200 ns later at the latest. For how long the power is away does not matter, also not if that is shorter
    void lost() {
        int64_t off = now(), back = off + (chance(20) ? from_to(1, 10) : from_to(11, 500)), moves[8];
        for (auto &m : moves) m = chance(50) ? off + 4 : off + from_to(1, 8);
        moves[6] = std::min(moves[6], back);    // with CE# and RE# low the flash drives DQ as soon as it can
        while (now() < std::max(back, off + 8)) {
            int64_t t = now() + 1;
            if (t == moves[0]) p.cle = false;
            if (t == moves[1]) p.ale = false;
            if (t == moves[2]) p.we_n = false;
            if (t == moves[3]) p.re_n = false;
            if (t == moves[4]) p.ce_n = false;
            if (t == moves[5]) p.wp_n = false;
            if (t == moves[6]) p.dq_en = 0;
            if (t == moves[7]) p.dq = 0;
            if (t == back) p.power = true;
            step();
        }
        if (p.power) {                          // it is back already, and nobody may drive a pin for 50 us from then on
            until(back + 1999 + slack());
            p.ce_n = true, step(), ce_rise = now();
            p.we_n = p.re_n = p.wp_n = true, step(), wp_move = now();
            p.ce_n = false, step(), ce_fall = now();
            we_fall = we_rise = re_fall = re_rise = last_address = release = now() - 1;
        } else {
            supply();
        }
    }
    void reset() { command(0xFF), wait_ready(); }
};

// ---------------------------------------------------------------- what a host does all day
struct Block {
    uint32_t number = 0;
    int next = 0;                               // the page that comes next
    bool torn = false;                          // an erase has not come to its end
    std::vector<int> cut;                       // pages whose program has not come to its end
};

class Life : public Host {
  public:
    std::vector<Block> blocks;                  // the ones that the flash in Verilog still knows, at most one for each place
    uint32_t next_block = 0;
    enum Busy { PROGRAM, ERASE, READ };

    using Host::Host;

    Block &some() {
        if (blocks.empty() || (blocks.size() < Beside::KEEP && chance(20)) || chance(3)) {
            Block b;
            b.number = next_block += blocks.empty() ? below(5000) : 1 + (chance(70) ? below(8) : below(3000));
            if (b.number < Beside::BLOCKS) {
                blocks.erase(std::remove_if(blocks.begin(), blocks.end(), [&](const Block &o) { return o.number % Beside::KEEP == b.number % Beside::KEEP; }), blocks.end());
                blocks.push_back(b);
                seen["blocks"]++;
                return blocks.back();
            }
        }
        return blocks[below(uint32_t(blocks.size()))];
    }

    // A page where the limit at the moment of the cut is the moment of one of its cells, or one more: one of them has just changed, or just not. Returns the clock
    // cycle of such a cut, or 0. No page has one for every cell, but every other page has one
    int64_t aim(bool erase, uint32_t block, uint32_t page) {
        static std::map<uint32_t, int64_t> when[2];
        uint64_t takes = erase ? T_BERS : T_PROG, state = SEED + uint64_t(erase), key = keel_splitmix64(&state) ^ (uint64_t(block) << 40 | uint64_t(page) << 24);
        uint8_t cells[Beside::PAGE];
        std::vector<int64_t> found;
        if (when[erase].empty())
            for (int64_t k = T_WB / 25 + 1; uint64_t(k) * 25 < T_WB + takes; k++) when[erase][uint32_t((((uint64_t(k) * 25 - T_WB) << 24) + takes - 1) / takes)] = k;
        array_look(onfi_array(c.flash), block, page, cells);
        for (uint32_t bit = 0; bit < 8 * sizeof cells; bit++) {
            uint64_t h = key ^ bit;
            uint32_t moment = uint32_t(keel_splitmix64(&h) >> 40);
            if (erase && cells[bit / 8] >> bit % 8 & 1) continue;
            for (uint32_t limit : {moment, moment + 1})
                if (when[erase].count(limit)) found.push_back(when[erase][limit]);
        }
        return found.empty() ? 0 : found[below(uint32_t(found.size()))];
    }

    // The end of a program or an erase: it gets its time, or a reset stops it, or the power goes, after `aimed` clock cycles if that is not 0. Returns the clock cycles
    // from the command to there, 0 if it was left alone
    int64_t the_end(int64_t takes, int64_t aimed = 0) {
        int64_t from = we_rise, k;
        if (aimed) {
            seen["cut when a cell is at the limit"]++;
        } else if (chance(35)) {
            wait_ready();
            return 0;
        }
        k = aimed ? aimed : chance(10) ? from_to(1, 9) : chance(10) ? takes - from_to(0, 6) : from_to(4, uint32_t(takes) + 4);
        if (!aimed && chance(30)) {             // a reset
            k = std::max<int64_t>(k, 4);
            until(from + std::max<int64_t>(0, k - 60));
            command(0xFF, from + k);
            k = we_rise - from;
            wait_ready();
            seen["stopped by a reset"] += k < takes;
            return k;
        }
        cut_in = k - 1;
        try {
            wait(k + 10);
        } catch (Off &) {
            lost();
            reset();
        }
        return k;
    }

    void program(Block &b) {
        uint32_t at = chance(50) ? 0 : below(528), n = at == 0 && chance(80) ? 528 : from_to(0, std::min(528 - at, chance(70) ? 40u : 528u)), kind = below(4);
        int page = b.next;
        int64_t aimed = chance(25) ? aim(false, b.number, uint32_t(page)) : 0;
        if (aimed) at = 0, n = 528, kind = 0;
        command(0x80), column(at), row(b.number, uint32_t(page));
        bool gone = false, called_off = !aimed && chance(8);
        for (uint32_t i = 0; i < n; i++) {
            write(DATA, kind == 0 ? 0 : kind == 1 ? uint8_t(below(256)) : kind == 2 ? uint8_t(~(1u << below(8))) : uint8_t(below(256) | below(256)));
            if (called_off && chance(5)) break;
        }
        if (called_off) {
            seen["called off"]++;
            if (chance(50)) reset();
            return;
        }
        command(0x10);
        int64_t k = the_end((T_WB + T_PROG + 24) / 25, aimed);
        gone = k * 25 <= T_WB && k;             // the cells had not begun to move
        if (!gone) b.next++;
        if (k && !gone && k * 25 < T_WB + T_PROG) b.cut.push_back(page), seen["programs cut"]++;
        seen["programs"]++;
        if (aimed) whole_page(b.number, uint32_t(page));
    }

    void erase(Block &b) {
        uint32_t page = b.next ? below(uint32_t(b.next)) : 0;
        int64_t aimed = b.next && chance(40) ? aim(true, b.number, page) : 0;
        command(0x60), row(b.number, below(32)), command(0xD0);
        int64_t k = the_end((T_WB + T_BERS + 24) / 25, aimed);
        seen["erases"]++;
        if (aimed) whole_page(b.number, page);
        if (k && k * 25 <= T_WB) return;
        if (k && k * 25 < T_WB + T_BERS) b.torn = true, seen["erases cut"]++;
        else b.torn = false, b.next = 0, b.cut.clear();
    }

    void whole_page(uint32_t block, uint32_t page) {
        command(0x00), column(0), row(block, page), command(0x30), let_go(), wait_ready();
        for (int i = 0; i < 528; i++) read_one();
    }
    void read(Block &b) {
        uint32_t page = !b.cut.empty() && chance(60) ? uint32_t(b.cut[below(uint32_t(b.cut.size()))]) : b.next && chance(90) ? below(uint32_t(b.next)) : below(32);
        uint32_t number = b.number, at = chance(60) ? 0 : below(528), n = std::min(528 - at, chance(40) ? 528u : from_to(1, 60));
        if (chance(3)) number = std::min(next_block + 1 + below(20), Beside::BLOCKS - 1);             // one that nobody has ever written
        command(0x00), column(at), row(number, page);
        if (chance(3)) return;                  // and then something else
        command(0x30);
        let_go();
        wait_ready();
        if (chance(10)) read_with_ce(std::min(n, 20u));
        else while (n--) read_one();
        seen["pages read"]++;
        if (b.torn) seen["pages read of a torn block"]++;
        else if (std::count(b.cut.begin(), b.cut.end(), int(page)) && number == b.number) seen["torn pages read"]++;
    }

    // Somebody else has the bus, and CE# is high
    void others() {
        until(std::max(we_rise + 1, re_rise + 1) + slack());
        p.ce_n = true, step(), ce_rise = now();
        for (uint32_t i = from_to(1, 60); i--; step()) {
            if (!p.we_n || chance(30)) p.we_n = !p.we_n;
            if (chance(30)) p.re_n = !p.re_n;
            if (now() > we_rise + 1 && chance(30)) p.cle = below(2), p.ale = below(2);
            if (now() > ce_rise + 8 && chance(30)) p.dq = uint8_t(below(256)), p.dq_en = uint8_t(below(2) ? 0xFF : 0);
        }
        p.we_n = p.re_n = true, step();
        we_rise = re_rise = now();
        wait(slack());
        p.ce_n = false, step(), ce_fall = now();
        seen["CE# high for others"]++;
    }

    void write_protected(Block &b) {
        until(std::max(we_rise + 1, re_rise + 1));
        p.wp_n = false, step(), wp_move = now();
        if (b.next < 32 && !b.torn && chance(50)) {
            command(0x80), column(0), row(b.number, uint32_t(b.next));
            for (int i = 0; i < 5; i++) write(DATA, 0);
            command(0x10);
        } else {
            command(0x60), row(b.number, 0), command(0xD0);
        }
        wait(from_to(1, 400));
        p.wp_n = true, step(), wp_move = now();
        seen["WP# low"]++;
    }

    void day(int operations) {
        supply();
        reset();
        while (operations--) {
            Block &b = some();
            if (chance(6)) cut_in = below(chance(50) ? 60 : 6000);
            try {
                uint32_t what = below(100);
                if (what < 40) {
                    if (b.torn || b.next == 32) erase(b);
                    else program(b);
                } else if (what < 85) {
                    read(b);
                } else if (what < 93) {
                    erase(b);
                } else if (what < 95) {
                    reset();
                } else if (what < 98) {
                    others();
                } else {
                    write_protected(b);
                }
            } catch (Off &) {                   // somewhere. What was going on then? To be sure, this block is not written again before it has been erased
                seen["cuts anywhere"]++;
                b.torn = true;
                lost();
                reset();
            }
            if (cut_in >= 0) cut_in = -1;
            if (onfi_violations(c.flash)) throw "a mistake in this test: " + c.violation();
        }
        // In the end, every page that is not whole
        for (Block &b : blocks)
            for (int page = 0; page < b.next; page++)
                if (b.torn || std::count(b.cut.begin(), b.cut.end(), page)) {
                    whole_page(b.number, uint32_t(page));
                    seen["torn pages read"]++;
                }
        wait(20);
    }

};

// ---------------------------------------------------------------- what the flash in Verilog cannot do, and what nobody may do
static int wrongs() {
    struct Case { const char *name; bool in_c; std::function<void(Host &)> before, then; };
    auto nothing = [](Host &) {};
    auto zeros = [](Host &h, uint32_t block, uint32_t page, int n = 4) {
        h.command(0x80), h.column(0), h.row(block, page);
        for (int i = 0; i < n; i++) h.write(Host::DATA, 0);
    };
    auto program = [=](Host &h, uint32_t block, uint32_t page) { zeros(h, block, page), h.command(0x10), h.wait_ready(); };
    auto erase = [](Host &h, uint32_t block) { h.command(0x60), h.row(block, 0), h.command(0xD0); };
    auto fetch = [](Host &h, uint32_t block, uint32_t page, uint32_t at = 0) { h.command(0x00), h.column(at), h.row(block, page), h.command(0x30), h.let_go(); };
    auto cut = [](Host &h, int k) { h.cut_in = k - 1; try { h.wait(k + 1); } catch (Off &) { h.lost(), h.reset(); } };
    const uint32_t A = 700, B = A + Beside::KEEP;                      // two blocks for which there is only one place
    const std::vector<Case> cases = {
        {"a page of a block that it has forgotten is read", false, [=](Host &h) { program(h, A, 0), program(h, B, 0); }, [=](Host &h) { fetch(h, A, 0), h.wait_ready(); }},
        {"a page of a block that it has forgotten is written", false, [=](Host &h) { program(h, A, 0), program(h, B, 0); }, [=](Host &h) { zeros(h, A, 1, 0); h.wait(3); }},
        {"the erase of a block that it has forgotten is cut", false, [=](Host &h) { program(h, A, 0), program(h, B, 0), erase(h, A); }, [=](Host &h) { cut(h, T_BERS / 50); }},
        {"a command before a reset", true, [=](Host &h) { h.cut_in = 10; try { h.wait(11); } catch (Off &) { h.lost(); } }, [](Host &h) { h.command(0x80), h.wait(1); }},
        {"a command while it is busy", true, [=](Host &h) { erase(h, A); }, [](Host &h) { h.command(0x00), h.wait(1); }},
        {"10h without 80h", true, nothing, [](Host &h) { h.command(0x10), h.wait(1); }},
        {"10h after 60h", true, [](Host &h) { h.command(0x60), h.row(A, 0); }, [](Host &h) { h.command(0x10), h.wait(1); }},
        {"30h after four address cycles", true, [](Host &h) { h.command(0x00), h.column(0), h.write(Host::ADDRESS, 0), h.write(Host::ADDRESS, 0); }, [](Host &h) { h.command(0x30), h.wait(1); }},
        {"D0h after four address cycles", true, [](Host &h) { h.command(0x60), h.row(A, 0), h.write(Host::ADDRESS, 0); }, [](Host &h) { h.command(0xD0), h.wait(1); }},
        {"six address cycles", true, [](Host &h) { h.command(0x00), h.column(0), h.row(A, 0); }, [](Host &h) { h.write(Host::ADDRESS, 0), h.wait(1); }},
        {"an address without a command", true, nothing, [](Host &h) { h.write(Host::ADDRESS, 0), h.wait(1); }},
        {"a block that there is not: read", true, nothing, [=](Host &h) { fetch(h, Beside::BLOCKS, 0); }},
        {"a block that there is not: written", true, nothing, [=](Host &h) { zeros(h, 3 * Beside::BLOCKS, 0), h.command(0x10), h.wait(1); }},
        {"a block that there is not: erased", true, nothing, [=](Host &h) { erase(h, 7 * Beside::BLOCKS), h.wait(1); }},
        {"data without a program", true, nothing, [](Host &h) { h.write(Host::DATA, 0), h.wait(1); }},
        {"data behind the end of the page", true, [](Host &h) { h.command(0x80), h.column(527), h.row(A, 0), h.write(Host::DATA, 0); }, [](Host &h) { h.write(Host::DATA, 0), h.wait(1); }},
        {"a page is written twice", true, [=](Host &h) { program(h, A, 0); }, [=](Host &h) { zeros(h, A, 0, 0), h.command(0x10), h.wait(1); }},
        {"a page is left out", true, [=](Host &h) { program(h, A, 0), zeros(h, A, 2); }, [](Host &h) { h.command(0x10), h.wait(1); }},
        {"a page is written after an erase that was cut", true, [=](Host &h) { erase(h, A), cut(h, 5), zeros(h, A, 0); }, [](Host &h) { h.command(0x10), h.wait(1); }},
        {"data for a page that is written, and then the program is called off", false, [=](Host &h) { program(h, A, 0), zeros(h, A, 0, 0); }, [](Host &h) { h.write(Host::DATA, 0), h.wait(1); }},
        {"RE# without data", true, [](Host &h) { h.let_go(); }, [](Host &h) { h.read_one(), h.wait(1); }},
        {"RE# while it is busy", true, [=](Host &h) { fetch(h, A, 0), h.wait(T_R / 50); }, [](Host &h) { h.read_one(), h.wait(1); }},
        {"RE# behind the end of the page", true, [=](Host &h) { fetch(h, A, 0, 527), h.wait_ready(), h.read_one(); }, [](Host &h) { h.read_one(), h.wait(1); }},
        {"CLE and ALE together", true, [](Host &h) { h.command(0x00); }, [](Host &h) { h.wait(2), h.p.ale = true, h.step(), h.wait(1), h.p.we_n = false, h.step(), h.wait(1), h.p.we_n = true, h.step(), h.wait(1); }},
        {"a command while nobody drives DQ", true, [](Host &h) { h.command(0x00); }, [](Host &h) { h.wait(2), h.p.dq_en = 0x7F, h.step(), h.wait(1), h.p.we_n = false, h.step(), h.wait(1), h.p.we_n = true, h.step(), h.wait(1); }},
        {"both drive DQ", true, [=](Host &h) { fetch(h, A, 0), h.wait_ready(), h.read_one(); }, [](Host &h) { h.wait(2), h.p.dq_en = 0xFF, h.step(), h.wait(1); }},
        {"WE# goes high while RE# is low", true, [=](Host &h) { fetch(h, A, 0), h.wait_ready(), h.wait(10); }, [](Host &h) { h.p.re_n = false, h.step(), h.wait(2), h.p.we_n = false, h.step(), h.wait(2), h.p.we_n = true, h.step(), h.wait(1); }},
    };
    int bad = 0, n = 0, in_c = 0;
    auto check = [&](const std::string &name, bool expect_c, const std::function<void(Host &)> &before, const std::function<void(Host &)> &then) {
        Host h(5);
        h.supply(), h.reset();
        before(h);
        if (h.v.wrong || onfi_violations(h.c.flash)) bad++, printf("%s: `wrong` comes too soon, %s\n", name.c_str(), h.c.violation().c_str());
        h.compare = false;
        then(h);
        bool c = onfi_violations(h.c.flash) != 0;
        if (!h.v.wrong || c != expect_c) bad++, printf("%s: `wrong` is %d, and the model in C says \"%s\"\n", name.c_str(), h.v.wrong, h.c.violation().c_str());
        n++, in_c += c;
    };
    for (const Case &k : cases) check(k.name, k.in_c, k.before, k.then);
    // Every other command byte there is. The model in C knows 70h, 90h and ECh, and here they are as wrong as any other
    for (int b = 0; b < 256; b++)
        if (b != 0x00 && b != 0x60 && b != 0x80 && b != 0xFF)
            check("command " + std::to_string(b), b != 0x70 && b != 0x90 && b != 0xEC, nothing, [=](Host &h) { h.command(uint8_t(b)), h.wait(1); });
    printf("%d things that it cannot do or nobody may do: `wrong` says so %d times. %d of them are violations for the model in C, too\n", n, n - bad, in_c);
    return bad;
}

int main(int argc, char **argv) {
    uint64_t first = argc > 1 ? strtoull(argv[1], nullptr, 0) : 1, n = argc > 2 ? strtoull(argv[2], nullptr, 0) : 200, cycles = 0, bytes = 0, cuts = 0;
    std::map<std::string, uint64_t> seen;
    for (uint64_t seed = first; seed < first + n; seed++) {
        Life h(seed);
        std::string why;
        try {
            h.day(60);
        } catch (Different &) {
            why = h.c.why;
        } catch (std::string &s) {
            why = s;
        }
        if (!why.empty()) {
            printf("flash %" PRIu64 ": %s\n", seed, why.c_str());
            for (size_t i = h.said.size() > 40 ? h.said.size() - 40 : 0; i < h.said.size(); i++) puts(h.said[i].c_str());
            return 1;
        }
        cycles += h.c.compared, bytes += h.c.bytes, cuts += onfi_cuts(h.c.flash);
        for (auto &[what, count] : h.seen) seen[what] += count;
    }
    printf("%" PRIu64 " flashes, %" PRIu64 " clock cycles, %" PRIu64 " power cuts: the same answer on every cycle. On %" PRIu64 " of them the flash drove DQ\n ", n, cycles, cuts, bytes);
    for (auto &[what, count] : seen) printf(" %s %" PRIu64 ";", what.c_str(), count);
    printf("\n");
    return wrongs() != 0;
}
