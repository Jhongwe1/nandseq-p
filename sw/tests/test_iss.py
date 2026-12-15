# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Model tests: one or more tests per rule in docs/isa.md (section numbers in the names)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, isa  # noqa: E402
from nandseq.iss import Core, uart_decode  # noqa: E402


def make(src, v1=False, clkdiv=1, en=True, **cfg):
    """A core with a program loaded at 0 and registers set directly (no host traffic)."""
    head = ".program t\n" + (".pio_version 1\n" if v1 else "")
    p = asm.assemble_one(head + src)
    c = Core(p.words)
    regs = p.default_registers()
    c.execctrl = regs["execctrl"] | cfg.pop("execctrl", 0)
    c.pinctrl = cfg.pop("pinctrl", regs["pinctrl"])
    c.shiftctrl = cfg.pop("shiftctrl", regs["shiftctrl"])
    c.clkdiv = isa.clkdiv(clkdiv)
    assert not cfg, cfg
    c.en = int(en)
    return c


def run(c, n, **inputs):
    trace = []
    for _ in range(n):
        c.step(**inputs)
        trace.append((c.pc, c.pins, c.dirs))
    return trace


# 5.1, 5.2: lane ticks and 1 + delay
def test_5_2_instruction_takes_one_plus_delay_ticks():
    c = make("set pins, 1 [2]\nset pins, 0\n", pinctrl=isa.pinctrl(set_count=1, set_base=8))
    pcs = [t[0] for t in run(c, 8)]
    assert pcs == [1, 1, 1, 0, 1, 1, 1, 0]


def test_5_1_clock_divider():
    c = make("set x, 1\nset x, 2\n", clkdiv=3)
    pcs = [t[0] for t in run(c, 7)]
    assert pcs == [0, 0, 1, 1, 1, 0, 0]          # a tick on every third edge


def test_5_1_divider_zero_means_65536():
    c = make("nop\n", clkdiv=0)
    run(c, 65535)
    assert c.pc == 0
    c.step()
    assert c.pc == 0 and c.div == 0              # the tick ran `nop` (wrap 0..0), counter wrapped


def test_5_1_enable_takes_effect_on_the_next_edge():
    c = make("set x, 7\n", en=False)
    c.bus_write(isa.REG_CTRL, isa.ctrl(enable=1))
    c.step()
    assert c.en == 1 and c.x == 0                # this edge only latched EN
    c.step()
    assert c.x == 7


# 5.3, 5.4: stalls and next PC
def test_5_4_wrap_costs_no_tick():
    c = make("set x, 1\n.wrap_target\nset y, 1\nset y, 2\n.wrap\n")
    assert [t[0] for t in run(c, 5)] == [1, 2, 1, 2, 1]


def test_5_4_taken_jmp_beats_wrap():
    c = make("set x, 1\n.wrap_target\nnop\njmp x--, 4\n.wrap\nnop\nset y, 7\n")
    assert [t[0] for t in run(c, 4)] == [1, 2, 4, 5]
    c = make(".wrap_target\nnop\njmp x--, 3\n.wrap\nnop\nnop\n")
    assert [t[0] for t in run(c, 4)] == [1, 0, 1, 3]   # X = 0: no jump, wrap; then X = 0xFFFFFFFF: jump


def test_jmp_x_dec_tests_before_decrement():
    c = make("set x, 0\njmp x--, 0\nnop\n")
    run(c, 2)
    assert c.x == 0xFFFFFFFF and c.pc == 2       # X was 0: no jump, still decremented


def test_jmp_conditions():
    c = make("set x, 3\nset y, 3\njmp x!=y, 0\njmp !osre, 0\njmp pin, 0\nset x, 1\n",
             execctrl=isa.execctrl(jmp_pin=16))
    run(c, 6)
    assert c.x == 1                              # no condition held (OSR empty, pin 16 low)
    c = make("jmp pin, 2\nset x, 9\nset x, 5\n", execctrl=isa.execctrl(jmp_pin=16))
    run(c, 4, ui_in=1)                           # ui_in[0] is pin 16, seen after the synchronizer
    assert c.x in (5, 9)


# 4: input synchronizer
def test_4_inputs_seen_two_cycles_late():
    c = make(".wrap_target\nmov x, pins\n.wrap\n", pinctrl=isa.pinctrl(in_base=16))
    c.step(ui_in=0)
    c.step(ui_in=0x5A)                           # pads change before edge 2
    c.step(ui_in=0x5A)
    assert c.x == 0
    c.step(ui_in=0x5A)
    assert c.x & 0xFF == 0x5A                    # the instruction at edge 4 sees it


def test_4_own_output_readback_latency():
    # SET writes pin 8 at edge 1; the lane can see it at edge 1 + 3 = 4
    c = make("set pins, 1\n.wrap_target\nmov x, pins\n.wrap\n",
             pinctrl=isa.pinctrl(set_count=1, set_base=8, in_base=8))
    xs = [c.step() or c.x & 1 for _ in range(5)]
    assert xs == [0, 0, 0, 1, 1]


def test_4_pin_map_and_directions():
    c = make("set pindirs, 3\nset pins, 1\n", pinctrl=isa.pinctrl(set_count=2, set_base=0))
    run(c, 2)
    assert c.uio_oe == 0b11 and c.uio_out == 0b01
    c = make("set pins, 31\n", pinctrl=isa.pinctrl(set_count=5, set_base=13))
    run(c, 1)
    assert c.pins == (1 << 13) | (1 << 14)       # pins 15-17 do not exist as outputs


# 5.5: side-set
def test_5_5_side_set_on_first_tick_even_when_stalled():
    c = make(".side_set 1\npull side 1\nnop side 0\n", pinctrl=isa.pinctrl(sideset_count=1, sideset_base=8))
    run(c, 3)
    assert c.pins >> 8 & 1 == 1 and c.stalled   # stalled on the empty FIFO with the pin high
    c.pins = 0                                   # pretend something else changed the pin
    run(c, 3)
    assert c.pins == 0                           # the stalled instruction does not side-set again


def test_5_5_side_set_wins_over_out():
    c = make(".side_set 1\nset pins, 0 side 1\n", pinctrl=isa.pinctrl(sideset_count=1, sideset_base=8,
                                                                      set_count=1, set_base=8))
    run(c, 1)
    assert c.pins >> 8 & 1 == 1


def test_5_5_optional_side_set_and_pindirs():
    c = make(".side_set 1 opt pindirs\nnop side 1\nnop\n",
             pinctrl=isa.pinctrl(sideset_count=2, sideset_base=3))
    run(c, 1)
    assert c.dirs == 1 << 3
    c.dirs = 0
    run(c, 1)
    assert c.dirs == 0                           # no side-set on an instruction without `side`


# OUT, IN, shift directions, counts
def test_out_right_and_left():
    c = make("pull\nout x, 4\nout y, 8\n")
    c.txf.append(0x12345678)
    run(c, 3)
    assert (c.x, c.y, c.osr_count) == (0x8, 0x67, 12)
    c = make("pull\nout x, 4\nout y, 8\n", shiftctrl=isa.shiftctrl(out_shiftdir=0))
    c.txf.append(0x12345678)
    run(c, 3)
    assert (c.x, c.y) == (0x1, 0x23)


def test_in_right_and_left_and_saturation():
    c = make("set x, 5\nin x, 3\nin null, 29\nin x, 1\n")
    run(c, 3)
    assert (c.isr, c.isr_count) == (0b101, 32)   # 101 enters from the left, 29 zeros push it to the bottom
    run(c, 1)
    assert (c.isr, c.isr_count) == (0x80000002, 32)   # the count saturates at 32
    c = make("set x, 5\nin x, 3\nin x, 3\n", shiftctrl=isa.shiftctrl(in_shiftdir=0))
    run(c, 3)
    assert (c.isr, c.isr_count) == (0b101101, 6)


def test_out_pc_isr_and_exec():
    c = make("pull\nout isr, 7\nout pc, 5\nset y, 1\nset y, 2\n")
    c.txf.append((3 << 7) | 0x55)               # ISR gets 0x55; then PC <- 3
    run(c, 4)
    assert (c.isr, c.isr_count, c.y) == (0x55, 7, 1)
    c = make("pull\nout exec, 16\nset x, 1\n")
    c.txf.append(0xE03F)                          # set x, 31
    run(c, 3)
    assert c.x == 31 and c.pc == 2               # the EXEC'd instruction does not move the PC
    run(c, 1)
    assert c.x == 1


def test_exec_ignores_delay_of_out_but_not_of_executee():
    c = make("pull\nout exec, 16 [7]\nset x, 2\n")
    c.txf.append(0xE321)                          # set x, 1 [3]
    run(c, 3)
    assert c.x == 1
    run(c, 3)
    assert c.x == 1                              # executee's 3 delay ticks
    run(c, 1)
    assert c.x == 2


# PUSH, PULL, autopush, autopull (5.6)
def test_pull_block_noblock_ifempty():
    c = make("pull\n")
    run(c, 3)
    assert c.stalled and c.pc == 0 and c.fdebug & isa.FDEBUG_TXSTALL
    c = make("set x, 9\npull noblock\n")
    run(c, 2)
    assert (c.osr, c.osr_count) == (9, 0)
    c = make("pull\npull ifempty\n")
    c.txf.extend([1, 2])
    run(c, 2)
    assert c.osr == 1 and len(c.txf) == 1       # OSR count 0 < 32: ifempty does nothing


def test_push_iffull_noblock_and_rxstall():
    c = make("in null, 4\npush iffull\n", shiftctrl=isa.shiftctrl(push_thresh=8))
    run(c, 2)
    assert not c.rxf and c.isr_count == 4
    c = make(".wrap_target\npush noblock\n.wrap\n")
    run(c, 6)
    assert len(c.rxf) == 4 and c.fdebug & isa.FDEBUG_RXSTALL


def test_autopush_stalls_without_changes_when_full():
    c = make(".wrap_target\nin x, 8\n.wrap\n", shiftctrl=isa.shiftctrl(autopush=1, push_thresh=16))
    run(c, 8)                                    # 4 words pushed
    assert len(c.rxf) == 4
    run(c, 2)
    assert c.isr_count == 8 and c.stalled       # the second IN of the 5th word waits, ISR unchanged
    c.rxf.popleft()
    run(c, 1)
    assert len(c.rxf) == 4 and c.isr_count == 0 and not c.stalled


def test_5_6_autopull_refill_rules():
    sc = isa.shiftctrl(autopull=1, pull_thresh=8)
    c = make(".wrap_target\nout x, 8\n.wrap\n", shiftctrl=sc)
    c.txf.extend([0x11, 0x22])
    run(c, 1)
    assert c.stalled and c.osr == 0x11 and c.osr_count == 0   # empty OSR: refill and stall
    run(c, 1)
    assert c.x == 0x11 and c.osr == 0x22 and c.osr_count == 0  # OUT empties it: refilled on the same tick
    run(c, 1)
    assert c.x == 0x22 and c.osr_count == 8
    run(c, 2)
    assert c.stalled and c.fdebug & isa.FDEBUG_TXSTALL


def test_5_6_refill_during_delay_and_pull_fence():
    sc = isa.shiftctrl(autopull=1, pull_thresh=32)
    c = make("nop [5]\npull\nout x, 32\n", shiftctrl=sc)
    c.txf.append(7)
    run(c, 1)
    assert c.osr == 7 and c.osr_count == 0      # refilled on the first tick (nop's tick)
    c.txf.append(8)
    run(c, 6)                                    # delay, then PULL is a no-op fence (OSR full)
    assert c.pc == 2 and c.osr == 7 and len(c.txf) == 1
    run(c, 1)
    assert c.x == 7 and c.osr == 8              # OUT, and the refill on the same tick


# MOV
def test_mov_ops_and_status():
    c = make("set x, 1\nmov y, ::x\nmov isr, !y\n")
    run(c, 3)
    assert (c.y, c.isr) == (0x80000000, 0x7FFFFFFF)
    c = make("mov x, status\n", execctrl=isa.execctrl(status_sel=0, status_n=2))
    c.txf.append(1)
    run(c, 1)
    assert c.x == 0xFFFFFFFF                     # TX level 1 < 2
    c = make("mov x, status\n", execctrl=isa.execctrl(status_sel=2, status_n=5))
    c.irq = 1 << 5
    run(c, 1)
    assert c.x == 0xFFFFFFFF


def test_mov_pins_uses_in_mapping_and_in_count():
    c = make(".wrap_target\nmov x, pins\n.wrap\n", shiftctrl=isa.shiftctrl(in_count=3),
             pinctrl=isa.pinctrl(in_base=16))
    run(c, 4, ui_in=0xFF)
    assert c.x == 0b111


def test_mov_pindirs_rp2350():
    c = make("mov pindirs, !null\n", v1=True, pinctrl=isa.pinctrl(out_count=4, out_base=2))
    run(c, 1)
    assert c.dirs == 0b111100


# IRQ and WAIT
def test_irq_wait_and_host_clear():
    c = make("irq wait 3\nset x, 1\n")
    run(c, 4)
    assert c.irq == 1 << 3 and c.stalled and c.x == 0
    c.bus_write(isa.REG_IRQ, 1 << 3)            # host clears it (write 1 to clear)
    run(c, 1)
    assert c.irq == 0
    run(c, 1)
    assert not c.stalled and c.pc == 1
    run(c, 1)
    assert c.x == 1


def test_irq_set_wins_over_clear():
    c = make("irq set 2\n")
    c.bus_write(isa.REG_IRQ, 1 << 2)
    run(c, 1)
    assert c.irq == 1 << 2


def test_wait_irq_clears_flag_and_rel():
    c = make("wait 1 irq 1 rel\nset x, 1\n")
    run(c, 2)
    assert c.stalled
    c.irq = 1 << 1                               # lane 0: rel adds 0
    run(c, 1)
    assert c.irq == 0 and not c.stalled


def test_wait_gpio_pin_jmppin():
    c = make("wait 1 gpio 18\nset x, 1\n")
    run(c, 3)
    assert c.x == 0
    run(c, 4, ui_in=1 << 2)                     # pin 18 = ui_in[2]
    assert c.x == 1
    c = make("wait 0 jmppin + 1\nset x, 1\n", v1=True, execctrl=isa.execctrl(jmp_pin=19))
    c.sync1 = c.sync2 = 0xFF << 16               # inputs already settled through the synchronizer
    run(c, 3, ui_in=0xFF)
    assert c.x == 0
    run(c, 4, ui_in=0xFF & ~(1 << 4))           # pin 20 = 19 + 1
    assert c.x == 1


# 8: reserved encodings
def test_8_reserved_is_nop_with_delay_and_flag():
    c = make(".word 0xE160\nset x, 1\n")       # SET to destination 011, delay 1
    pcs = [t[0] for t in run(c, 3)]
    assert pcs == [1, 1, 0] and c.fdebug & isa.FDEBUG_ILLEGAL and c.x == 1


# 10.2, 10.3: RESTART and forced instructions
def test_10_2_restart_keeps_config_pins_irq():
    c = make("set pins, 1\nset x, 5\nirq set 1\npull\n", pinctrl=isa.pinctrl(set_count=1, set_base=8))
    c.txf.extend([1, 2])
    run(c, 3)
    c.bus_write(isa.REG_CTRL, isa.ctrl(enable=1, restart=1))
    c.step()
    assert (c.pc, c.x, len(c.txf), c.fdebug) == (0, 0, 0, 0)
    assert c.pins >> 8 & 1 and c.irq == 2 and c.en == 1


def test_10_3_forced_instruction_only_when_stopped():
    c = make("nop\n", en=False)
    sm_instr = isa.reg_sm(0, isa.SM_INSTR)
    c.force(0xE03F)                              # set x, 31
    c.step()                                     # the write: taken, not run yet
    assert c.x == 0 and c.bus_read(sm_instr) == 0xE03F
    c.step()                                     # it runs on the edge after its write
    assert c.x == 31 and c.pc == 0 and c.bus_read(sm_instr) == c.imem[0]
    c.force(0x0003)                              # jmp 3
    c.step()
    c.step()
    assert c.pc == 3
    c.force(0x80A0)                              # pull block: would stall -> dropped
    c.step()
    assert not c.fdebug
    c.step()
    assert c.fdebug & isa.FDEBUG_FORCE_ERR and c.pc == 3
    c.en = 1
    c.fdebug = 0
    c.force(0xE021)
    c.step()                                     # refused on its write edge, while the lane runs
    assert c.fdebug & isa.FDEBUG_FORCE_ERR and c.x == 31
    c.step()
    assert c.x == 31


def test_10_3_forced_instruction_runs_before_an_enable_on_the_next_edge():
    c = make("set x, 1\n", en=False)
    c.force(0xE03F)                              # set x, 31
    c.step()
    c.bus_write(isa.REG_CTRL, isa.ctrl(enable=1))
    c.step()                                     # the forced SET runs; the lane is enabled
    assert (c.x, c.en) == (31, 1)
    c.step()                                     # the first tick
    assert c.x == 1


def test_10_3_restart_on_the_next_edge_drops_the_forced_instruction():
    c = make("nop\n", en=False, pinctrl=isa.pinctrl(set_count=1, set_base=8))
    c.force(0xE03F)                              # set x, 31
    c.step()
    c.bus_write(isa.REG_CTRL, isa.ctrl(restart=1))
    c.step()
    c.step()
    assert c.x == 0 and not c.force_valid and not c.fdebug


# host side (5.8)
def test_5_8_fifo_same_edge_rules():
    c = make("pull\n", en=False)
    for v in range(5):
        c.txf_push(v)
        c.step()
    assert list(c.txf) == [0, 1, 2, 3] and c.fdebug & isa.FDEBUG_TXOVER
    assert c.rxf_pop(0) == 0
    c.step()
    assert c.fdebug & isa.FDEBUG_RXUNDER


def test_registers_read_back():
    c = Core()
    assert c.bus_read(isa.REG_ID) == isa.ID_VALUE
    assert c.bus_read(isa.REG_DBG_CFGINFO) == isa.CFGINFO_VALUE
    for k in range(isa.LANES):
        assert c.bus_read(isa.reg_sm(k, isa.SM_EXECCTRL)) == isa.RESET_EXECCTRL
    c.bus_write(isa.reg_sm(2, isa.SM_SHIFTCTRL), 0xFFFFFFFF)
    c.step()
    assert c.bus_read(isa.reg_sm(2, isa.SM_SHIFTCTRL)) == isa.MASK_SHIFTCTRL
    assert c.bus_read(isa.reg_sm(1, isa.SM_SHIFTCTRL)) == isa.RESET_SHIFTCTRL
    c.bus_write(isa.reg_sm(1, isa.SM_ADDR), 7)   # ADDR is read-only
    c.step()
    assert c.bus_read(isa.reg_sm(1, isa.SM_ADDR)) == 0


# a whole protocol
UART_TX = """
.side_set 1 opt
    pull       side 1 [7]
    set x, 7   side 0 [7]
bitloop:
    out pins, 1
    jmp x-- bitloop   [6]
"""


def test_pico_examples_uart_tx_runs_unchanged():
    pc = isa.pinctrl(sideset_count=2, sideset_base=8, out_count=1, out_base=8)
    c = make(UART_TX, pinctrl=pc, clkdiv=2)
    for b in b"OK":
        c.txf.append(b)
    pins = []
    for _ in range(2 * 10 * 16 + 50):
        c.step()
        pins.append(c.pins >> 8 & 1)
    data, errors = uart_decode([1] + pins, 16)
    assert data == b"OK" and errors == 0


# ------------------------------------------------------------ several lanes (v1.1)
def block(src, lanes, v1=False):
    """A core with one program at address 0 and per-lane settings: {lane: dict(entry, pinctrl, ...)}."""
    head = ".program t\n" + (".pio_version 1\n" if v1 else "")
    p = asm.assemble_one(head + src)
    c = Core(p.words)
    regs = p.default_registers()
    for k, cfg in lanes.items():
        lane = c.lanes[k]
        cfg = dict(cfg)
        lane.pc = cfg.pop("entry", 0)
        lane.execctrl = regs["execctrl"] | cfg.pop("execctrl", 0)
        lane.pinctrl = cfg.pop("pinctrl", regs["pinctrl"])
        lane.shiftctrl = cfg.pop("shiftctrl", regs["shiftctrl"])
        lane.clkdiv = isa.clkdiv(cfg.pop("clkdiv", 1))
        lane.en = int(cfg.pop("en", True))
        assert not cfg, cfg
    return c


def test_5_8_higher_lane_wins_a_pin():
    c = block("set pins, 1\nset pins, 0\n", {
        0: dict(pinctrl=isa.pinctrl(set_count=1, set_base=8)),
        1: dict(entry=1, pinctrl=isa.pinctrl(set_count=1, set_base=8))})
    c.step()
    assert c.pins >> 8 & 1 == 0                  # lane 0 wrote 1, lane 1 wrote 0 on the same edge
    c.lanes[1].en = 0
    c.step()                                     # lane 0 now runs `set pins, 0`, then wraps to `set pins, 1`
    c.step()
    assert c.pins >> 8 & 1 == 1


def test_5_8_lanes_merge_different_pins():
    c = block("set pins, 1\n", {k: dict(pinctrl=isa.pinctrl(set_count=1, set_base=8 + k)) for k in range(4)})
    c.step()
    assert (c.pins >> 8) & 15 == 15


def test_irq_rel_adds_the_lane_number():
    c = block("irq set 1 rel\n", {2: {}})
    c.step()
    assert c.irq == 1 << 3                      # (1 + 2) mod 4
    c = block("irq set 6 rel\n", {3: {}})
    c.step()
    assert c.irq == 1 << 5                      # bit 2 kept: 4 | ((2 + 3) mod 4)


def test_two_lanes_wait_for_each_other():
    # lane 0 raises flag 0 and waits for flag 1; lane 1 waits for flag 0, then raises flag 1
    src = "irq set 0\nwait 1 irq 1\nset x, 1\nwait 1 irq 0\nirq set 1\nset y, 2\n"
    c = block(src, {0: {}, 1: dict(entry=3)})
    for _ in range(8):
        c.step()
    l0, l1 = c.lanes[:2]
    assert l0.x == 1 and l1.y == 2
    # exact timing: lane 1 sees flag 0 one tick after lane 0 set it, and clears it when its wait ends
    c = block(src, {0: {}, 1: dict(entry=3)})
    pcs = []
    for _ in range(5):
        c.step()
        pcs.append((c.lanes[0].pc, c.lanes[1].pc, c.irq))
    # edge 5: lane 1 has wrapped to `irq set 0` and raises flag 0 again
    assert pcs == [(1, 3, 1), (1, 4, 0), (1, 5, 2), (2, 0, 0), (3, 1, 1)], pcs


def test_ctrl_starts_lanes_together_and_restarts_one():
    c = block("set x, 1\nset x, 2\n", {k: dict(en=False, clkdiv=3) for k in range(4)})
    c.bus_write(isa.REG_CTRL, isa.ctrl(enable=0b1011, clkdiv_restart=0b1011))
    for _ in range(4):
        c.step()
    assert [l.x for l in c.lanes] == [1, 1, 0, 1] and [l.pc for l in c.lanes] == [1, 1, 0, 1]
    c.lanes[1].txf.append(5)
    c.bus_write(isa.REG_CTRL, isa.ctrl(enable=0b1011, restart=0b0010))
    c.step()
    assert c.lanes[1].pc == 0 and c.lanes[1].x == 0 and not c.lanes[1].txf
    assert c.lanes[0].x == 1 and c.lanes[3].x == 1


def test_fifo_registers_use_pio_layout():
    c = block("nop\n", {k: dict(en=False) for k in range(4)})
    for v in range(5):
        c.txf_push(v, lane=2)
        c.step()
    c.lanes[1].rxf.extend([7, 8])
    assert c.bus_read(isa.REG_FLEVEL) == (4 << 16) | (2 << 12)
    fstat = c.bus_read(isa.REG_FSTAT)
    assert fstat >> 16 & 15 == 0b0100 and fstat >> 24 & 15 == 0b1011     # TX full: lane 2; TX empty: others
    assert fstat >> 8 & 15 == 0b1101                                     # RX empty: all but lane 1
    assert c.bus_read(isa.REG_FDEBUG) == 1 << (16 + 2)                   # TXOVER, lane 2
    assert c.bus_read(isa.reg_rxf(1)) == 7
    c.rxf_pop(1)
    c.step()
    assert list(c.lanes[1].rxf) == [8]
    assert c.status_byte() == (0b0010 << 4) | 0b0100
    c.bus_write(isa.REG_FDEBUG, 1 << (16 + 2))
    c.step()
    assert c.bus_read(isa.REG_FDEBUG) == 0


def test_force_goes_to_its_own_lane():
    c = block("nop\n", {0: {}, 2: dict(en=False)})
    c.force(0xE03F, lane=2)                      # set x, 31 on stopped lane 2 while lane 0 runs
    c.step()
    c.step()
    assert c.lanes[2].x == 31 and not c.lanes[0].fdebug
    c.force(0xE03F, lane=0)                      # lane 0 runs: refused
    c.step()
    assert c.lanes[0].fdebug & isa.FDEBUG_FORCE_ERR
    assert c.bus_read(isa.REG_NSDEBUG) == 1 << 8


def test_sm_instr_reads_the_next_instruction():
    c = block("set x, 1\nout exec, 16\n", {0: dict(shiftctrl=isa.shiftctrl(), en=False)})
    assert c.bus_read(isa.reg_sm(0, isa.SM_INSTR)) == 0xE021
    c.lanes[0].osr, c.lanes[0].osr_count = 0xE042, 0
    c.lanes[0].pc = 1
    c.en = 1
    c.step()                                     # out exec, 16 latches `set y, 2`
    assert c.bus_read(isa.reg_sm(0, isa.SM_INSTR)) == 0xE042
