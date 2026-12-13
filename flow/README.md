# flow: physical-design helpers

What is here: [rc_fit.py](rc_fit.py), which fits the wire capacitance and resistance per metal layer
that LibreLane's estimates should use, from a routed design and its extracted SPEF. The GDS itself is
built by the Tiny Tapeout GitHub Action, not by anything in this folder.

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
