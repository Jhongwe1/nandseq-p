# SQRL Acorn CLE-215+, as https://docs.fpgas.online/en/latest/boards/acorn/overview/specifications.html has it.
# The card's flash, its memory and PCI Express are left alone: no pin of them is here, and nextpnr leaves a pin that has no name without a driver.
set_property -dict {PACKAGE_PIN J19 IOSTANDARD DIFF_SSTL15} [get_ports clk200_p]
set_property -dict {PACKAGE_PIN H19 IOSTANDARD DIFF_SSTL15} [get_ports clk200_n]

# The plug P2 of the card: K2 goes to GPIO15 of the Raspberry Pi, its RXD0, and J2 comes from GPIO14, its TXD0. This is /dev/ttyAMA0
set_property -dict {PACKAGE_PIN K2 IOSTANDARD LVCMOS33 DRIVE 8 SLEW SLOW} [get_ports serial_tx]
set_property -dict {PACKAGE_PIN J2 IOSTANDARD LVCMOS33 PULLTYPE PULLUP} [get_ports serial_rx]

set_property -dict {PACKAGE_PIN G3 IOSTANDARD LVCMOS33 DRIVE 8 SLEW SLOW} [get_ports {led[0]}]
set_property -dict {PACKAGE_PIN H3 IOSTANDARD LVCMOS33 DRIVE 8 SLEW SLOW} [get_ports {led[1]}]
set_property -dict {PACKAGE_PIN G4 IOSTANDARD LVCMOS33 DRIVE 8 SLEW SLOW} [get_ports {led[2]}]
set_property -dict {PACKAGE_PIN H4 IOSTANDARD LVCMOS33 DRIVE 8 SLEW SLOW} [get_ports {led[3]}]
