#!/usr/bin/env python3
# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""acorn_divide.py N < routed.fasm > other.fasm: the same design, but the PLL divides its 1,600 MHz by N for the clock, and not by 40. N is even, from 2 to 126"""
import re
import sys

n = int(sys.argv[1])
assert n % 2 == 0 and 2 <= n <= 126
text, changed = re.subn(r"(\.CLKOUT0_CLKOUT1_(?:HIGH|LOW)_TIME\[5:0\] = 6'b)([01]+)", lambda m: m[1] + format(n // 2, "06b"), sys.stdin.read())
assert changed == 2, f"{changed} lines have the divider, and not two"
sys.stdout.write(text)
