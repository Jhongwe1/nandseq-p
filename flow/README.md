# flow: physical-design helpers

What is here:

- [rc_fit.py](rc_fit.py) fits the wire capacitance and resistance per metal layer that LibreLane's
  estimates should use, from a routed design and its extracted SPEF.
- [gl_xcheck.py](gl_xcheck.py) checks a gate-level netlist and its simulation: what drives every flop's
  reset pin, what drives every output pin, which nets still hold X at a given time, and, for an X flop,
  the logic behind its D input.
- [figures.py](figures.py), with [wave_svg.py](wave_svg.py), draws the write-up's waveform figures
  (`docs/figures/`) from the whole-chip tests: each test runs alone with only the chip's pins in the
  waveform (`+dump_top` in `test/tb.v`), and the window to draw is found from the pins.
- [shape.py](shape.py) says which shape this commit has, how many lanes and how many words of BUF, and changes it: the
  defaults in `src/project.v`, the block for the shape in `src/config.json`, and the numbers in the datasheet
  (`docs/info.md`), which have to agree. `--check` compares
  what this commit gives LibreLane with the configuration of a layout that was made, variable by variable.
- [area.py](area.py) estimates where the area goes, with Yosys and IHP's typical-corner library: the
  chip with 1 to 4 lanes, one lane split into parts, and two parts alone. These are synthesis
  estimates for comparing parts, not the routed design's numbers.

The GDS itself is built by the Tiny Tapeout GitHub Action, not by anything in this folder.

## Why `LAYERS_RC` is in `src/config.json`

IHP's sg13cmos5l PDK leaves `LAYERS_RC` empty, so during placement and routing LibreLane estimates
wire capacitance from the tech LEF. OpenRCX, which signoff timing uses, extracts about twice that
(IHP-Open-PDK issue 1282 reports the same). The timing repair steps then work against wires that are
too light: on this design with two lanes, the estimate after global routing showed +0.25 ns of setup
slack where signoff found −4.8 ns.

The values in `src/config.json` come from this run:

- Four lanes, 60 MHz, `SYNTH_STRATEGY` `AREA 0`, LibreLane 3.1.0rc1 (the Tiny Tapeout `ttihp27a`
  flow), IHP PDK commit `e73adb4045731ddec21634146d536380057f6a26`.
- `python3 flow/rc_fit.py runs/wokwi/final/def/tt_um_jhongwe1_nandseq.def runs/wokwi/55-openroad-rcx/nom/tt_um_jhongwe1_nandseq.nom.spef Metal1=8.4375e-04,6.8784e-05 Metal2=5.15e-04,9.302e-05 Metal3=5.15e-04,9.2e-05 Metal4=5.15e-04,9.1788e-05`
  (the `Layer=res,cap` arguments are the tech LEF values the flow had used, to compare against).
- Result: 44,609 nets; extracted / estimated capacitance 2.05, between 2.02 and 2.09 in every range
  of net length. Capacitance in `LAYERS_RC` is the "layers only" fit (it predicts 98.7 % of the
  extracted total). Resistance stays at the tech LEF value: the fit agrees with it within 1.4 %, and
  signoff extraction takes resistance from the LEF (`-lef_res`).

Every routing layer has to be in the table, TopMetal1 included: LibreLane fills in the LEF values
only for corners that have no entry at all, so a layer missing from a corner's entry gets no wire RC.

## When to fit again

- After a large change to the RTL or the floorplan: denser routing has more coupling (two lanes gave
  1.94 against four lanes' 2.05).
- When IHP publishes extraction rules made for sg13cmos5l (IHP-Open-PDK pull request 1237). The
  current rules file is the SG13G2 one, so the fit matches signoff, not necessarily the silicon.

## Gate-level X check

The first four-lane GDS run failed 1 of the 15 gate-level tests: a register read returned X. The
reset was synchronous then, and synthesis had merged it into each flop's D logic. For one flop the
merged logic gives 0 during reset whatever the flop holds, so the silicon would reset, but a
simulator gets X while the flop is X, and the flop stayed X to the end. The reset is now
asynchronous (`docs/isa.md` D10). `gl_xcheck.py` is what found the flop, and what shows it is gone:

```sh
# every flop's reset pin; exit 1 if any flop is reset only through its D logic
python3 flow/gl_xcheck.py resets test/gate_level_netlist.v
# after `make GATES=yes` in test/: nets still X 1 us after the start (reset ends at 300 ns)
python3 flow/gl_xcheck.py xs test/tb.fst 1000 --netlist test/gate_level_netlist.v
```

On the netlist of GDS run 49092801854 (synchronous reset), `resets` finds all 3,027 flops' reset
pins tied high, and `xs` finds 40 nets at X, one of them a flop output, with its D logic:

```
X \core.dbg_state[2016]  <- sg13cmos5l_dfrbpq_1 _63244_ (RESET_B=net17225, D=_02469_(X), ...)
  X _02469_  <- sg13cmos5l_a21oi_1 _37036_ (A1=_12360_(X), A2=_12363_, B1=_12362_(X))
    X _12360_  <- sg13cmos5l_xnor2_1 _37030_ (A=net20817(X), B=_12358_)
      X net20817  <- sg13cmos5l_dlygate4sd3_1 hold20818 (A=\core.dbg_state[2016](X))
    X _12362_  <- sg13cmos5l_nor2_1 _37034_ (A=_12360_(X), B=_00919_)
```

That is D = ~((a & A2) | ~(a | e)), where a is the flop's own output XNOR another signal, and e is
`_00919_`. During reset the waveform has A2 = 1 and e = 0, so D = 0 for either value of a. `fst2vcd` (OSS CAD Suite) reads the waveform;
the script itself needs only Python.

## Output pins straight from a flop

`uo_out[6]` cuts the power of a flash chip in the write-up's experiment. It used to be decoded from the
trigger's state, and in one layout it cut twice: the state went from armed (001) to delay (010), bit 1
arrived before bit 0, and for a moment the pin showed pulse (011). The RTL has no such moment, and the
proof of "one cut per arming" looks at whole cycles, so neither could see it. In a gate-level simulation
without delays it depends on the buffers that the layout puts between each of the two flops and the
decoder: here two hold buffers for bit 0 and one for bit 1. Two four-lane layouts of the same RTL had
other buffers there and passed the same tests. So the netlist itself is checked:

```sh
# exit 1 if there is logic between a flop and an output pin
python3 flow/gl_xcheck.py pins test/gate_level_netlist.v
```

On the netlists made before the change it finds 15 pins, `uo_out[6:0]` and `uio_oe[7:0]`. The change
gives them flip-flops that are loaded with the pin's next level (`docs/isa.md` 4 and D13).
