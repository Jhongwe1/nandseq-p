// Copyright (c) 2026 Chung-Wei Lan
// SPDX-License-Identifier: Apache-2.0
//
// behind_a_terminal PATH [MHZ]: the whole board of boards/acorn.v in simulation (Verilator), from its clock pin to its serial pins. The other end of the serial port is a
// pseudo terminal, and PATH becomes a link to it. So the programs that talk to a real board can talk to this one: board.py, play.py. A character takes as many
// clock cycles on the wire as at the rate that the program has set, if the FPGA has a clock of 40 MHz, or of MHZ. It runs until it is stopped, and says at the end how many
// cycles there were.
#include "Vboard.h"
#include <cstdio>
#include <cstdlib>
#include <csignal>
#include <fcntl.h>
#include <termios.h>
#include <unistd.h>
#ifdef __APPLE__
#include <util.h>
#else
#include <pty.h>
#endif

static volatile sig_atomic_t stop;
static double rate_of(int fd) {
    struct termios t;
    tcgetattr(fd, &t);
    speed_t s = cfgetospeed(&t);
#ifdef __linux__
    return s == B1000000 ? 1e6 : s == B115200 ? 115200 : 1e6;
#else
    return s ? double(s) : 115200;
#endif
}

int main(int argc, char **argv) {
    int master, slave;
    char name[256];
    struct termios raw;
    double hz = (argc == 3 ? atof(argv[2]) : 40) * 1e6;
    if (argc < 2 || openpty(&master, &slave, name, nullptr, nullptr) || tcgetattr(slave, &raw)) return 1;
    cfmakeraw(&raw);
    cfsetspeed(&raw, B115200);
    tcsetattr(slave, TCSANOW, &raw);
    unlink(argv[1]);
    if (symlink(name, argv[1])) return 1;
    fcntl(master, F_SETFL, O_NONBLOCK);
    signal(SIGTERM, [](int) { stop = 1; });
    signal(SIGINT, [](int) { stop = 1; });
    printf("%s: the board\n", argv[1]);
    fflush(stdout);

    Vboard board;
    board.serial_rx = 1;
    unsigned long long cycle = 0;
    double in_next = 0, out_next = 0, bit = hz / 115200;
    int in_left = 0, in_word = 0, out_left = 0, out_word = 0, was = 1;
    for (; !stop; cycle++) {
        if (in_left ? cycle >= in_next : cycle % 64 == 0) {           // to the board: ten bits for a character, the start bit first
            unsigned char c;
            if (!in_left && read(master, &c, 1) == 1) {
                bit = hz / rate_of(slave);
                in_word = 0x200 | c << 1;
                in_left = 11;
                in_next = cycle;
            }
            if (in_left) {
                board.serial_rx = in_left == 1 ? 1 : in_word >> (10 - (in_left - 1)) & 1;
                in_next += bit;
                in_left--;
            }
        }
        board.clk200_p = 1, board.clk200_n = 0, board.eval();
        board.clk200_p = 0, board.clk200_n = 1, board.eval();
        int tx = board.serial_tx;
        if (!out_left && was && !tx) {                                // from the board: in the middle of each bit
            out_left = 9;
            out_next = cycle + 1.5 * (hz / rate_of(slave));
        } else if (out_left && cycle >= out_next) {
            out_word = out_word >> 1 | tx << 8;
            out_next += hz / rate_of(slave);
            if (!--out_left) {
                unsigned char c = out_word & 0xFF;
                if (out_word >> 8 & 1) (void)!write(master, &c, 1);
            }
        }
        was = tx;
    }
    unlink(argv[1]);
    printf("%llu clock cycles\n", cycle);
}
