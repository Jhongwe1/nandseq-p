# Copyright (c) 2026 Chung-Wei Lan
# SPDX-License-Identifier: Apache-2.0
"""Model tests for the storage extensions (docs/isa.md section 9), one or more per rule."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from nandseq import asm, isa  # noqa: E402
from nandseq.iss import Core  # noqa: E402

PCUT = 6                     # TRIG_CTRL PIN 6: pin 14, uo_out[6]


def make(src, clkdiv=1, en=True, **cfg):
    """A core with a program loaded at 0 and lane 0's registers set directly (no host traffic)."""
    p = asm.assemble_one(".program t\n" + src)
    c = Core(p.words)
    regs = p.default_registers()
    c.execctrl = regs["execctrl"] | cfg.pop("execctrl", 0)
    c.pinctrl = cfg.pop("pinctrl", regs["pinctrl"])
    c.shiftctrl = cfg.pop("shiftctrl", regs["shiftctrl"])
    c.clkdiv = isa.clkdiv(clkdiv)
    assert not cfg, cfg
    c.en = int(en)
    return c


def host(c, *writes, **inputs):
    """One register write per edge, as the SPI port issues them."""
    for index, value in writes:
        c.bus_write(index, value)
        c.step(**inputs)


def pcut(c):
    return (c.uo_lane >> PCUT) & 1


# ------------------------------------------------------------------ 9.1 TS
def test_9_1_ts_counts_edges_and_an_instruction_reads_the_count_before_its_edge():
    c = make("in ts, 32\n", shiftctrl=isa.shiftctrl(autopush=1, push_thresh=32))
    for _ in range(4):
        c.step()
    assert list(c.rxf) == [0, 1, 2, 3]
    assert c.bus_read(isa.REG_TS) == 4


def test_9_1_two_reads_k_edges_apart_differ_by_k():
    c = make("in ts, 32 [3]\n", shiftctrl=isa.shiftctrl(autopush=1, push_thresh=32))
    for _ in range(16):
        c.step()
    assert list(c.rxf) == [0, 4, 8, 12]


def test_9_1_mov_from_ts_with_operations():
    c = make("mov x, ts\nmov y, ::ts\nmov isr, ~ts\n")
    for _ in range(3):
        c.step()
    assert c.x == 0 and c.y == int(f"{1:032b}"[::-1], 2) and c.isr == ~2 & 0xFFFFFFFF


def test_9_1_restart_does_not_change_ts_and_ts_wraps():
    c = make("nop\n")
    for _ in range(5):
        c.step()
    host(c, (isa.REG_CTRL, isa.ctrl(enable=1, restart=1)))
    assert c.ts == 6
    c.ts = 0xFFFFFFFF
    c.step()
    assert c.ts == 0


# ------------------------------------------------------- 9.2 WAIT timeout
def wait_core(x, timeout=True, clkdiv=1):
    c = make(f"set x, {x}\nwait 1 gpio 20\nset y, 1\n", clkdiv=clkdiv)
    c.nsctrl = 1 if timeout else 0
    return c


def test_9_2_wait_spends_x_and_gives_up_when_x_is_0():
    c = wait_core(3)
    pcs = []
    for _ in range(7):
        c.step()
        pcs.append((c.pc, c.x))
    # set x; three stalled ticks spend X; the fourth tick finds X = 0 and completes; then set y
    assert pcs[:6] == [(1, 3), (1, 2), (1, 1), (1, 0), (2, 0), (0, 0)]
    assert c.y == 1


def test_9_2_without_the_timeout_wait_stalls_and_keeps_x():
    c = wait_core(3, timeout=False)
    for _ in range(20):
        c.step()
    assert (c.pc, c.x, c.stalled) == (1, 3, 1)


def test_9_2_x_minus_final_x_is_the_ticks_stalled():
    c = wait_core(10)
    for _ in range(3):                       # set x, then two stalled ticks
        c.step()
    for _ in range(3):                       # pin 20 high: seen 2 edges later (synchronizer)
        c.step(ui_in=1 << 4)
    assert c.pc == 2 and c.x == 10 - 4       # stalled on 4 ticks before the pin was seen


def test_9_2_budget_counts_lane_ticks_not_edges():
    c = wait_core(2, clkdiv=3)
    for _ in range(9):                       # ticks on edges 3, 6, 9: set x, then 2 stalls
        c.step()
    assert (c.pc, c.x) == (1, 0)
    for _ in range(3):
        c.step()
    assert c.pc == 2                         # the next tick times out


def test_9_2_wait_irq_timeout_does_not_clear_the_flag_and_a_hit_does():
    c = make("set x, 1\nwait 1 irq 5\nset y, 1\n")
    c.nsctrl = 1
    for _ in range(4):
        c.step()
    assert c.y == 1 and c.irq == 0           # timed out
    c = make("set x, 1\nwait 1 irq 5\nset y, 1\n")
    c.nsctrl = 1
    c.irq = 1 << 5
    for _ in range(3):
        c.step()
    assert c.y == 1 and c.irq == 0 and c.x == 1      # the flag was set: cleared, X unchanged


def test_9_2_timeout_is_per_lane():
    c = wait_core(1)
    c.nsctrl = 0b10                          # lane 1 only
    for _ in range(10):
        c.step()
    assert (c.pc, c.x) == (1, 1)


def test_9_2_forced_wait_that_would_stall_is_dropped_and_x_kept():
    c = make("nop\n", en=False)
    c.nsctrl = 1
    c.x = 5
    wait = asm.assemble_one(".program f\nwait 1 gpio 20\n").words[0]
    host(c, (isa.reg_sm(0, isa.SM_INSTR), wait))
    c.step()                                 # a forced instruction runs on the edge after its write
    assert c.x == 5 and c.fdebug & isa.FDEBUG_FORCE_ERR
    c.x = 0
    c.fdebug = 0
    host(c, (isa.reg_sm(0, isa.SM_INSTR), wait))
    c.step()
    assert c.x == 0 and not c.fdebug         # X = 0: the forced WAIT times out at once


# ------------------------------------------------------------ 9.3 trigger
def trig_core(delay, width, flag=3, invert=0, program="irq set 3\njmp 1\n", en=True):
    c = make(program, en=False)
    host(c, (isa.REG_TRIG_DELAY, delay), (isa.REG_TRIG_WIDTH, width),
         (isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=flag, pin=PCUT, invert=invert)))
    if en:
        c.en = 1
    return c


def levels(c, n):
    out = []
    for _ in range(n):
        c.step()
        out.append(pcut(c))
    return out


def test_9_3_pulse_starts_delay_plus_2_edges_after_irq_set_and_lasts_width():
    for delay, width in [(0, 1), (5, 3), (12, 2)]:
        c = trig_core(delay, width)
        lv = levels(c, delay + width + 10)
        # irq set runs on edge 1 (index 0); the pulse starts on edge 1 + delay + 2
        start = 1 + delay + 2
        assert lv == [0] * (start - 1) + [1] * width + [0] * (len(lv) - start + 1 - width), (delay, width, lv)
        assert c.trig_state == isa.TRIG_DONE


def test_9_3_trigger_clears_its_flag_and_irq_wait_resumes_at_the_cut():
    c = trig_core(4, 2, program="irq wait 3\nset x, 1\njmp 2\n")
    hist = []
    for _ in range(12):
        c.step()
        hist.append((pcut(c), c.irq, c.pc))
    start = next(i for i, h in enumerate(hist) if h[0])
    assert start == 1 + 4 + 2 - 1            # irq wait on edge 1, DELAY 4
    assert hist[start][1] == 0               # the flag is cleared on the edge the pulse starts
    assert hist[start][2] == 0               # on that edge the lane still saw the flag set...
    assert hist[start + 1][2] == 1           # ...and it goes on at its next tick


def test_9_3_one_cut_per_arming():
    c = trig_core(0, 1, program="irq set 3\nirq set 3 [7]\njmp 1\n")
    lv = levels(c, 60)
    assert sum(lv) == 1                      # the program sets the flag again and again
    host(c, (isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=3, pin=PCUT)))
    assert 1 in levels(c, 20)                # re-armed by the host: one more pulse


def test_9_3_width_0_holds_until_the_host_writes_trig_ctrl():
    c = trig_core(2, 0)
    assert levels(c, 200)[-1] == 1 and c.trig_state == isa.TRIG_PULSE
    host(c, (isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=0, pin=PCUT)))
    assert pcut(c) == 0 and c.trig_state == isa.TRIG_OFF


def test_9_3_invert_and_state_readback():
    c = trig_core(3, 2, invert=1)
    assert pcut(c) == 1
    assert c.bus_read(isa.REG_TRIG_CTRL) >> 16 == isa.TRIG_ARMED
    lv = levels(c, 12)
    assert lv.count(0) == 2 and lv[-1] == 1
    assert c.bus_read(isa.REG_TRIG_CTRL) == isa.trig_ctrl(arm=1, flag=3, pin=PCUT, invert=1) | (isa.TRIG_DONE << 16)


def test_9_3_trigger_pin_wins_over_a_lane_and_lanes_read_it():
    # the lane drives pin 14 high all the time; the trigger, armed on flag 0 set by the host, pulls it
    # low (INVERT) for 4 cycles; IN PINS sees that 2 edges later
    c = make("set pins, 1\nin pins, 1\npush noblock\njmp 1\n",
             pinctrl=isa.pinctrl(set_count=1, set_base=14, in_base=14))
    host(c, (isa.REG_TRIG_WIDTH, 4), (isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=0, pin=PCUT, invert=1)))
    seen = []
    c.bus_write(isa.REG_IRQ_FORCE, 1)
    for _ in range(30):
        c.step()
        seen.append(pcut(c))
        while c.rxf:
            c.rxf.popleft()
    assert seen.count(0) == 4 and c.pins >> 14 & 1 == 1      # the lane's level is still 1


def test_9_3_host_write_wins_and_a_flag_set_on_the_clear_edge_stays():
    c = trig_core(3, 1, en=False)
    host(c, (isa.REG_IRQ_FORCE, 1 << 3))
    assert c.trig_state == isa.TRIG_ARMED and c.irq == 1 << 3      # seen on the next edge
    c.step()
    assert c.trig_state == isa.TRIG_DELAY
    host(c, (isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=3, pin=PCUT)))
    assert c.trig_state == isa.TRIG_ARMED                          # the write restarted it
    c = trig_core(0, 1, en=False)
    host(c, (isa.REG_IRQ_FORCE, 1 << 3))
    c.step()                                                        # armed -> delay
    c.bus_write(isa.REG_IRQ_FORCE, 1 << 3)                          # set on the edge the trigger clears
    c.step()
    assert c.trig_state == isa.TRIG_PULSE and c.irq == 1 << 3


# ------------------------------------------------------------- 9.4 match
WE, CLE = 22, 20                             # ui_in[6], ui_in[4]


def match_core(**fields):
    c = make("nop\n", en=False)
    host(c, (isa.REG_MATCH_CTRL, isa.match_ctrl(flag=2, strobe=WE, qual=CLE, qual_level=1, **fields)))
    return c


def strobe(c, data, cle=1, we_edges=(0, 1), hold=3):
    """Drive data on pins 0-7 and CLE, then WE# low then high (or the given levels). The synchronizer
    and the unit start settled at the first levels."""
    c.sync1 = c.sync2 = c.raw_inputs(ui_in=(cle << 4) | (we_edges[0] << 6), uio_ext=data)
    c.match_last = we_edges[0]
    for we in we_edges:
        for _ in range(hold):
            c.step(ui_in=(cle << 4) | (we << 6), uio_ext=data)


def test_9_4_match_on_rising_strobe_with_qualifier_and_pattern():
    c = match_core(pattern=0x10)
    strobe(c, 0x10)
    assert c.irq == 1 << 2


def test_9_4_no_match_on_wrong_data_low_qualifier_or_falling_edge():
    for kw in [dict(data=0x11), dict(data=0x10, cle=0), dict(data=0x10, we_edges=(1, 0))]:
        c = match_core(pattern=0x10)
        strobe(c, **kw)
        assert c.irq == 0, kw


def test_9_4_fall_and_mask():
    c = match_core(pattern=0xD0, fall=1, mask=0xF0)
    strobe(c, 0xDA, we_edges=(1, 0))
    assert c.irq == 1 << 2


def test_9_4_flag_set_two_edges_after_the_pins_change():
    c = match_core(pattern=0x10)
    for _ in range(3):
        c.step(ui_in=1 << 4, uio_ext=0x10)
    c.step(ui_in=(1 << 4) | (1 << 6), uio_ext=0x10)     # WE# rises before this edge (sync1)
    c.step(ui_in=(1 << 4) | (1 << 6), uio_ext=0x10)     # sync2
    assert c.irq == 0
    c.step(ui_in=(1 << 4) | (1 << 6), uio_ext=0x10)     # the unit sees it
    assert c.irq == 1 << 2


def test_9_4_match_fires_the_trigger_without_a_lane():
    c = match_core(pattern=0x10)
    host(c, (isa.REG_TRIG_DELAY, 7), (isa.REG_TRIG_WIDTH, 5),
         (isa.REG_TRIG_CTRL, isa.trig_ctrl(arm=1, flag=2, pin=PCUT)))
    lv = []
    for data, we in [(0x80, 0), (0x80, 1), (0x10, 0), (0x10, 1)]:      # 80h (no hit), then 10h
        for _ in range(4):
            c.step(ui_in=(1 << 4) | (we << 6), uio_ext=data)
            lv.append(pcut(c))
    for _ in range(20):
        c.step(ui_in=(1 << 4) | (1 << 6), uio_ext=0x10)
        lv.append(pcut(c))
    rise_10h = 12                            # index of the edge where WE# rises with 10h
    first = lv.index(1)
    # pins reach the unit 2 edges later (sync), flag after that edge, then DELAY + 2 more edges
    assert first == rise_10h + 2 + 7 + 2 and sum(lv) == 5, (first, lv)


# --------------------------------------------------------------- 9.5 CRC
IN8 = asm.assemble_one(".program f\nin pins, 8\n").words[0]


def feed_in_pins(c, data, lane=0):
    """Read each byte with a forced IN PINS on a stopped lane, after the synchronizer settles."""
    for b in data:
        c.step(uio_ext=b)
        c.step(uio_ext=b)
        c.bus_write(isa.reg_sm(lane, isa.SM_INSTR), IN8)
        c.step(uio_ext=b)                     # the write
        c.step(uio_ext=b)                     # the IN runs (10.3)


def test_9_5_crc32c_check_value():
    c = make("nop\n", en=False, pinctrl=isa.pinctrl(in_base=0))
    host(c, (isa.REG_CRC_CTRL, isa.crc_ctrl(lane=0)))
    feed_in_pins(c, b"123456789")
    assert c.bus_read(isa.REG_CRC) != 0xE3069283       # the last byte is still in the input stage
    c.step()
    assert c.bus_read(isa.REG_CRC) == 0xE3069283


def test_9_5_write_sets_the_crc_so_a_crc_can_be_resumed():
    c = make("nop\n", en=False)
    host(c, (isa.REG_CRC_CTRL, isa.crc_ctrl(lane=0)), (isa.REG_CRC, isa.crc32c(b"123")))
    assert c.bus_read(isa.REG_CRC) == isa.crc32c(b"123")
    feed_in_pins(c, b"456789")
    c.step()
    assert c.bus_read(isa.REG_CRC) == 0xE3069283


def test_9_5_out_pins_bytes_and_only_the_selected_lane():
    c = make("out pins, 8\n", shiftctrl=isa.shiftctrl(autopull=1, pull_thresh=32),
             pinctrl=isa.pinctrl(out_count=8))
    host(c, (isa.REG_CRC_CTRL, isa.crc_ctrl(lane=0, out=1)))
    c.txf.extend([0x34333231, 0x38373635])
    for _ in range(12):
        c.step()
    assert c.bus_read(isa.REG_CRC) == isa.crc32c(b"12345678")
    c = make("out pins, 8\n", shiftctrl=isa.shiftctrl(autopull=1, pull_thresh=32),
             pinctrl=isa.pinctrl(out_count=8))
    host(c, (isa.REG_CRC_CTRL, isa.crc_ctrl(lane=1, out=1)))
    c.txf.extend([0x34333231])
    for _ in range(8):
        c.step()
    assert c.bus_read(isa.REG_CRC) == 0


def test_9_5_a_host_write_on_the_fold_edge_wins():
    c = make("nop\n", en=False)
    host(c, (isa.REG_CRC_CTRL, isa.crc_ctrl(lane=0)))
    c.step(uio_ext=0x55)
    c.step(uio_ext=0x55)
    c.bus_write(isa.reg_sm(0, isa.SM_INSTR), IN8)
    c.step(uio_ext=0x55)                    # the write
    c.step(uio_ext=0x55)                    # the IN runs: the byte is taken
    assert c.crc_valid
    host(c, (isa.REG_CRC, 0))               # ...and lost
    assert c.bus_read(isa.REG_CRC) == 0


def test_9_5_stalled_in_is_not_taken():
    c = make("in pins, 8\n", shiftctrl=isa.shiftctrl(autopush=1, push_thresh=8))
    host(c, (isa.REG_CRC_CTRL, isa.crc_ctrl(lane=0)))
    for _ in range(12):
        c.step(uio_ext=0xA5)
    assert len(c.rxf) == 4                  # the FIFO is full: IN stalls from the fifth on
    # the first IN ran on the edge that wrote CRC_CTRL, so it is not taken; the next two read the
    # synchronizer's zeros; the stalled ones are not taken either
    assert c.bus_read(isa.REG_CRC) == isa.crc32c(bytes([0, 0, 0xA5]))


# ------------------------------------------------------ reset values (10.1)
def test_10_1_extension_registers_after_reset():
    c = Core()
    assert c.bus_read(isa.REG_ID) == 0x4E530102
    assert c.bus_read(isa.REG_TRIG_CTRL) == isa.RESET_TRIG_CTRL
    assert c.uo_lane == 0
    for r in (isa.REG_TS, isa.REG_NSCTRL, isa.REG_TRIG_DELAY, isa.REG_TRIG_WIDTH, isa.REG_MATCH_CTRL,
              isa.REG_CRC_CTRL, isa.REG_CRC):
        assert c.bus_read(r) == 0, hex(r)
