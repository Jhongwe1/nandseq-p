# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Assembler tests. Expected words come from the encoding tables in the RP2040 and RP2350 datasheets,
worked out by hand, and from pioasm output printed in the RP2040 datasheet (section 3.5.2)."""
import glob
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, isa  # noqa: E402

CORPUS = os.path.join(os.path.dirname(__file__), "..", "..", "test", "corpus", "pico-examples")


def words(src, v1=False):
    head = ".program t\n" + (".pio_version 1\n" if v1 else "")
    return asm.assemble_one(head + src).words


def one(line, v1=False):
    # pad with nops so jmp targets up to 7 are inside the program
    return words(line + "\n" + "nop\n" * 7, v1)[0]


def test_datasheet_pioasm_output():
    p = asm.assemble_one(""".program squarewave_wrap
        set pindirs, 1
    .wrap_target
        set pins, 1 [1]
        set pins, 0 [1]
    .wrap
    """)
    assert p.words == [0xE081, 0xE101, 0xE100]          # RP2040 datasheet, generated squarewave_wrap.pio.h
    assert (p.wrap_target, p.wrap) == (1, 2)


@pytest.mark.parametrize("line,word", [
    ("jmp 5", 0x0005), ("jmp !x 3", 0x0023), ("jmp x-- 2", 0x0042), ("jmp !y, 1", 0x0061),
    ("jmp y-- 1", 0x0081), ("jmp x!=y 1", 0x00A1), ("jmp pin 1", 0x00C1), ("jmp !osre 7", 0x00E7),
    ("wait 1 gpio 5", 0x2085), ("wait 0 pin 3", 0x2023), ("wait 1 irq 2", 0x20C2),
    ("wait 1 irq 2 rel", 0x20D2), ("wait irq 1", 0x20C1), ("wait 0 gpio 31", 0x201F),
    ("in pins, 8", 0x4008), ("in x, 32", 0x4020), ("in null, 24", 0x4078), ("in osr 1", 0x40E1),
    ("in isr, 3", 0x40C3), ("in status, 1", 0x40A1),
    ("out pins, 1", 0x6001), ("out pindirs, 4", 0x6084), ("out pc, 5", 0x60A5), ("out exec, 16", 0x60F0),
    ("out isr, 32", 0x60C0), ("out null, 32", 0x6060), ("out y, 2", 0x6042),
    ("push", 0x8020), ("push iffull noblock", 0x8040), ("push block", 0x8020), ("pull", 0x80A0),
    ("pull ifempty noblock", 0x80C0), ("pull noblock", 0x8080), ("pull ifempty", 0x80E0),
    ("mov x, osr", 0xA027), ("mov pins, !x", 0xA009), ("mov pins, ~x", 0xA009), ("mov y, ::x", 0xA051),
    ("mov isr, null", 0xA0C3), ("mov exec, x", 0xA081), ("mov pc, y", 0xA0A2), ("nop", 0xA042),
    ("mov x, status", 0xA025), ("mov osr, isr", 0xA0E6),
    ("irq 3", 0xC003), ("irq wait 0 rel", 0xC030), ("irq clear 7", 0xC047), ("irq nowait 1", 0xC001),
    ("irq set 4", 0xC004),
    ("set pins, 1", 0xE001), ("set x, 31", 0xE03F), ("set pindirs, 3", 0xE083), ("set y 0", 0xE040),
    ("set x, 1 [31]", 0xFF21), ("SET X, 1", 0xE021),
])
def test_encodings(line, word):
    assert one(line) == word


@pytest.mark.parametrize("line,word", [
    ("wait 0 jmppin + 2", 0x2062), ("wait 1 jmppin", 0x20E0), ("mov pindirs, null", 0xA063),
    ("irq next set 2", 0xC01A), ("irq prev 1", 0xC009), ("irq prev wait 1", 0xC029),
    ("wait 1 irq next 3", 0x20DB),
])
def test_rp2350_encodings(line, word):
    assert one(line, v1=True) == word


def test_rp2350_features_need_version():
    with pytest.raises(asm.AsmError, match="requires .pio_version 1"):
        one("mov pindirs, null")


def test_side_set_programs():
    # pico-examples uart_tx: optional side-set
    p = asm.assemble_one(""".program uart_tx
    .side_set 1 opt
        pull       side 1 [7]
        set x, 7   side 0 [7]
    bitloop:
        out pins, 1
        jmp x-- bitloop   [6]
    """)
    assert p.words == [0x9FA0, 0xF727, 0x6001, 0x0642]
    assert p.default_registers()["execctrl"] >> 30 & 1 == 1          # SIDE_EN
    assert p.default_registers()["pinctrl"] >> 29 == 2               # SIDESET_COUNT incl. enable
    # pico-examples spi_cpha0: side-set on every instruction
    assert words(".side_set 1\nout pins, 1 side 0 [1]\nin pins, 1 side 1 [1]\n") == [0x6101, 0x5101]
    # pico-examples ws2812 (T1 = 3, T2 = 3, T3 = 4)
    p = asm.assemble_one(""".program ws2812
    .side_set 1
    .define public T1 3
    .define public T2 3
    .define public T3 4
    .wrap_target
    bitloop:
        out x, 1       side 0 [T3 - 1]
        jmp !x do_zero side 1 [T1 - 1]
    do_one:
        jmp  bitloop   side 1 [T2 - 1]
    do_zero:
        nop            side 0 [T2 - 1]
    .wrap
    """)
    assert p.words == [0x6321, 0x1223, 0x1200, 0xA242]
    assert ("T1", False) in p.public


def test_delay_and_side_order_both_ways():
    assert words(".side_set 2\nset x, 1 [3] side 2\nset x, 1 side 2 [3]\n") == [0xF321, 0xF321]


@pytest.mark.parametrize("src,msg", [
    ("jmp nowhere", "undefined symbol 'nowhere'"),
    ("set x, 32", "'set' value must be >= 0 and <= 31"),
    ("jmp 3", "beyond the end of the program"),
    ("in pins, 0", "bit count must be >= 1"),
    ("wait 2 pin 0", "polarity must be 0 or 1"),
    ("wait 1 irq 8", "irq number must be >= 0 and <= 7"),
    (".side_set 2\nnop side 1 [8]", "delay limit is 7"),
    (".side_set 1\nnop", "requires 'side'"),
    (".side_set 1 opt\nnop side 2", "maximum side set value is 1"),
    ("nop side 1", "has no .side_set"),
    ("frob x", "unknown instruction"),
    ("set q, 1", "invalid set destination"),
])
def test_errors_have_line_numbers(src, msg):
    with pytest.raises(asm.AsmError) as e:
        asm.assemble(".program t\n" + src + "\n", "f.pio")
    assert msg in str(e.value)
    assert str(e.value).startswith("f.pio:")


def test_error_line_number_is_exact():
    with pytest.raises(asm.AsmError, match=r"^f\.pio:4: "):
        asm.assemble(".program t\nnop\n/* a\ncomment */ set x, 99\n", "f.pio")


def test_expressions_and_defines():
    src = """.define N 3
    .program t
    .define public M (N * 2 + 1)
        set x, M
        set y, (32 / 5)
        set x, (-7 / 2 + 5)
        set x, (1 << 3 | 1)
        nop [N - 1]
    """
    p = asm.assemble_one(src)
    # 7; 6; -7/2 = -3 (C truncates) + 5 = 2; "|" binds tighter than "<<" in pioasm, so 1 << (3|1) = 8
    assert p.words[:4] == [0xE027, 0xE046, 0xE022, 0xE028]
    assert p.words[4] == 0xA242


def test_comments_and_code_blocks():
    src = """; header
    .program t   // trailing
    /* block
       comment */ set x, 1
    % c-sdk {
    static inline void f(void) { /* not pio */ }
    %}
    set y, 2 ; done
    """
    assert asm.assemble_one(src).words == [0xE021, 0xE042]


def test_wrap_defaults_and_relocate():
    p = asm.assemble_one(".program t\nloop:\nnop\njmp loop\n")
    assert (p.wrap_target, p.wrap) == (0, 1)
    assert asm.relocate(p.words, 5) == [0xA042, 0x0005]
    regs = p.default_registers(offset=5)
    assert isa.field(regs["execctrl"], 16, 12) == 6 and isa.field(regs["execctrl"], 11, 7) == 5


def test_output_formats():
    assert asm.to_readmemh([0xE001, 0x0000]) == "e001\n0000\n"
    assert asm.spi_load_frame([0xE001, 0x1234], addr=2) == bytes([0x01, 0x02, 0xE0, 0x01, 0x12, 0x34])


def test_disassembler_round_trip():
    lines = ["jmp x--, 2", "wait 1 pin 3", "in pins, 8", "out pc, 5", "push iffull noblock", "pull block",
             "mov x, !osr", "mov y, ::isr", "irq wait 3 rel", "irq clear 1", "set pindirs, 5", "nop",
             "in status, 1"]
    for line in lines:
        w = one(line)
        assert one(isa.disasm(w)) == w, line


@pytest.mark.skipif(not os.path.isdir(CORPUS), reason="corpus not present")
def test_pico_examples_corpus_assembles():
    files = sorted(glob.glob(os.path.join(CORPUS, "**", "*.pio"), recursive=True))
    assert len(files) >= 26
    programs = 0
    for f in files:
        for p in asm.assemble_file(f):
            assert 1 <= len(p.words) <= 32
            programs += 1
    assert programs == 36            # 26 files, 36 programs (pico-examples at test/corpus/pico-examples/COMMIT)
