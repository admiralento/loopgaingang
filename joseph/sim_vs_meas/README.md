# JAFWAK LDO: schematic simulation vs. lab measurement

`python sim_vs_meas.py` rebuilds the figures and tables from `data/` (simulation) and `../../char_results/` (lab).

- Simulation: `grp1_lib/en_ldo_layout_tb`, maestro view `maestro_372b_jk`, **schematic** view of `group_001_LDO` (not PEX), TT, 27 °C, VIN 1.8 V, 10 µF on VOUT. Transient tests ran in Spectre APS; DC_op and PSRR ran in plain Spectre with `load_switch = en_switch = 0`.
- Lab runs: enable-startup `20261202-193440`, iq `20261113-164519` (1.20 µA scope load removed), line-reg `20261117-181032`, psrr `20261120-143925`.
- Same definitions on both sides: start-up = EN crossing 0.9 V to VOUT at 99 %; shutdown = EN to VOUT at 10 %; dropout = VIN − VOUT where VOUT has dropped 1 % from its value at VIN 1.8 V.
- Measured start-up includes an ~11 ms turn-on delay seen in every Dec 2 run; not explained yet.
