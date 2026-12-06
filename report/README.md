# Report figures

Simulation (Cadence) and measurement (`ldo-bench` runs) on the same axes, for the report. This isn't part of the bench: it only reads files and never touches an instrument.

```
report/
├── make_figures.py   reads figures.toml, checks every input, draws the figures
├── figures.toml      which sim CSV goes with which measured run, one [[figure]] each
├── figures/          the output, committed: <name>.pdf (vector, for the report) and <name>.png (300 dpi),
│                     and the summary table (summary.csv, .pdf, .png)
├── tests/            tests for make_figures.py (run in the gate, `uv run poe verify`)
├── cadence/          export_sims.ocn: writes those CSVs from maestro results (runs in Cadence, on the server)
└── ruff.toml         the same lint / format rules as ldo_bench
```

## Drawing them

From `ldo_bench/` (the script runs in that uv environment, so there's nothing else to install):

```
uv run poe report-figures                       # every figure in figures.toml
uv run poe report-figures --only line_reg_1mA   # just one (repeatable)
uv run poe report-figures --only summary        # the summary table and the figures it reads
```

Regenerating with unchanged inputs gives byte-identical PDFs, so only real changes show in git.

## Exporting from Cadence

`cadence/export_sims.ocn` writes the CSVs from maestro's results, so they don't have to be exported by hand. It runs in Cadence on the server, not on the laptop:

1. **Find each run's `psf` folder** on the server. maestro keeps one per history and point:
   ```
   find <your simulation dir> -type d -name psf -path '*maestro*'
   ```
2. **Set `exportJobs`** at the top of the script: for each CSV, its name, its psf folder, the analysis (`'tran` or `'dc`) and the signals.
3. **List first.** With `exportListOnly = t`, load it in the Virtuoso CIW (`load("/path/to/export_sims.ocn")`). For each job it prints the analyses in that folder and every saved signal. Copy the VIN, EN and load-current names from there into `signals`. A terminal current is written as `"I:/V0/PLUS"`.
4. **Export.** Set `exportListOnly = nil` and load it again. It writes `<exportOutDir>/<name>.csv`.
5. **Copy the CSVs into `sim_results/`.** They're written to `~/sim_results/` on the server (`exportOutDir`). For example, from the laptop: `scp 'server:~/sim_results/*.csv' sim_results/`.

Besides net names (`"/vout"`) and terminal currents (`"I:/V0/PLUS"`), a job's `signals` can hold:

- **`"-I:/V0/PLUS"`:** minus that terminal current. A supply's terminal current is negative while it sources, so this is the input current as a positive number, which is what the enable input-current figure compares with the bench's `iin_a`.
- **`"PSRR:/vcc:/vout"`** (an `'ac` job): `dB20(v("/vcc") / v("/vout"))`, the PSRR in dB, against frequency in Hz. That's what the `psrr` kind plots.

Each CSV has an X and a Y column per signal, the same layout as Cadence's own "Export CSV". `make_figures.py` plots the figure's `sim_signal` (`/vout` by default), so extra signals in the file don't change the figure.

The script writes every time point Spectre saved, at full precision, and doesn't resample. A smoother curve needs a finer `maxstep` or strobe period in the simulation itself.

**Model libraries:** the script reads each run's netlist (`<psf>/../netlist/input.scs`) and writes its model includes into the CSV header as `modelFiles=file.scs:section,...`, as maestro's own export does. List mode prints them under `models:`. If it finds none, it says so, and that CSV can't be checked.

**Not verified:** Cadence isn't available here, so the script's list mode has run on your server but the export and the model reading haven't. The `'ac` / `PSRR:` and `-I:` forms haven't been run in Virtuoso at all. If a function or path doesn't match your Virtuoso version, the error names it.

## Same model library for every sim

Every `uv run poe report-figures` prints which model library each sim's header records, grouped. Two libraries would look like this (as the early hand exports did, before the re-export):

```
sim model libraries:
  tsmc180.scs: TT
    load_reg.csv
  cr018gpii_v1d0.scs: tt, tt_m, tt_3m, ... (33 sections)
    line_tran.csv, temp.csv
```

`same_models = true` at the top of `figures.toml` (it is on) makes a mismatch, or a sim that records no library, an error: nothing is drawn.

To get one library across the board in Cadence, put the model files in one place that every test uses. In ADE Assembler, that's a corner with the model files (file and section) set, enabled for every test, rather than each test's own model library setup. A test whose own setup differs then still runs on the corner's models.

## Adding a figure

1. **Export the sim from Cadence** into `sim_results/`, with `cadence/export_sims.ocn` or by hand. Each signal needs an X and a Y column, `<signal> (<params>) X` and `<signal> (<params>) Y`, like `/vout (iload=0.001) X,/vout (iload=0.001) Y`.
   - **Units:** X in A (load-reg), V (line-reg), °C (temp-curve) or s (load-tran, line-tran, enable-startup, enable-sine), Y in V.
   - **Transients:** one export can hold several events (`load_tran.csv` has the load steps and the enable). `sim_edges` picks the two edges a figure uses.
2. **Pick the measured run** in `char_results/`. It must be valid: not `_INVALID`, `_SIM` or `_PARTIAL`, and `"valid": true` in `summary.json`.
3. **Add a `[[figure]]` to `figures.toml`.** The keys are listed at the top of that file.
4. **Run `uv run poe report-figures`,** then commit `figures/`.

## PSRR, input current, the enable comparator and the summary table

- **PSRR** (`kind = "psrr"`): the sim's PSRR (dB) against frequency on a log axis, with the psrr run's `psrr_db` points. A point the bench flagged `floor_limited` (the VOUT ripple was at the meter's floor) is drawn hollow, since it's only a lower bound. The heading has the run's VIN, load and ripple amplitude; a sim whose header `iload` is more than 10 % from the run's load is refused, and so is a Y that can't be dB (over 200 in magnitude: a ratio exported by mistake).
- **Input current on the enable edges** (`kind = "enable-startup"`, `measured_signal = "iin"`): the run's `waveform_<edge>_iin.csv` (`iin_a`, the drop across the 0.1 Ω sense resistor, as saved, not smoothed) against the sim's `-I:/V0/PLUS`, in mA, on one axis. The edge checks are the same as for VOUT.
- **Enable comparator under a sine** (`kind = "enable-sine"`): the sim's comparator input (`sim_input`, `/en_analog` = EN_AIN) and output (`sim_signal`, `/en` = EN_OUT) against an `enable-sine --shape sine` run of EN_OUT (`waveform.csv`: `t_s`, `en_ain_v`, `en_out_v`, one capture). Two panels: (a) one input cycle of both signals, each side's t = 0 at its first rising switch; (b) EN_OUT against EN_AIN within 80 mV of the thresholds, with each side's VT+ and VT− marked.
  - **Thresholds, the same rule on both sides:** the output's midpoint crossings (halfway between its lowest and highest sample) come in one burst per switch, crossings closer than an eighth of the input period. The input at a burst's first crossing (interpolated) is the threshold, VT+ for a rise and VT− for a fall, averaged over the capture. Any further crossings in a burst are counted as chatter. The sim's first input cycle (its start-up) is skipped.
  - **Why not the bench's rule:** `ldo-bench enable-sine` takes the median input over *every* output crossing. That's fine on the board, but the sim's EN_OUT toggles 28 more times in 0.25 µs after each falling switch, and the median would land inside that burst. Without chatter the two rules agree within 1 mV (a test checks this).
  - **Chatter on the board isn't seen:** the AD2 samples at about 2 MS/s (0.49 µs), slower than the sim's 0.25 µs burst, so the measured "0.0" means there were no extra edges at that sample rate, not that none happened.
  - **Refused:** a square-wave run, a run of an output other than EN_OUT, a sim whose input frequency is more than 5 % off the run's, and a `waveform.csv` whose thresholds are more than 5 mV from its `summary.json` (which is the mean over all the run's captures; `waveform.csv` holds one).
- **Quiescent and shutdown current** (`kind = "iq"`): two panels against VIN, in µA: (a) enabled, (b) disabled. `measured` is an `iq` run of the total input current (`rail = "total"`); `measured_rails` adds `iq` runs of single rails (series method: BGR_VDD, OTA_VDD, VDD), each in its own colour. A reading under the DMM floor (`below_floor` in `data.csv`) is drawn hollow at the floor, an upper bound, never as a number. This is the only kind that draws **without a sim**: `sim` (enabled) and `sim_disabled` are optional, each a supply current in A against VIN in V (e.g. `-I:/V0/PLUS`), with `sim_signal` naming it; once given, they're drawn on their panel and fill the table's sim column (total input only). The committed figure uses the three valid series runs of 2026-11-13 and has no sim yet.
  - **Refused:** an `iq` run on EN_VDD (`--rail en`, removed from ldo-bench), a `measured` that isn't the total, a rail twice, a run without both states, and a sim whose Y isn't in A (over 0.1 in magnitude).
- **`[summary]`:** a table of single numbers from figures already in the manifest, each worked out by the same rule from the sim and from the run, written as `figures/<name>.csv` (plain text) and `.pdf` / `.png` (the same style as the figures):
  - **Every number quoted from these results (the slides, the report) comes from this table.** Don't work one out by hand: add a row here, with a test.
  - from an `enable` figure: start-up delay (EN edge to VOUT at 10 % of its enabled level), start-up time (EN edge to VOUT at 99 %), shutdown time (EN edge to VOUT at 10 %) and the enabled VOUT. t = 0 is `sim_edges` in the sim and the bench's EN trigger in the run. The enabled level is the sim's VOUT just before its EN-off edge, and the measured mean before the EN-off trigger.
  - from a `line_reg` figure, or a list of them (one row each, e.g. 1 mA and 20 mA): line regulation (mV/V), the least-squares slope of VOUT against VIN over 1.7 to 1.9 V, and dropout. Going down from VIN = 1.8 V (nominal), the first VIN where VOUT is 1 % below its 1.8 V value; dropout = that VIN minus VOUT there. The bench's own `line-reg` summary measures from VOUT at the top of the sweep (1.9 V) instead, so it reads higher (469 against 409 mV at 1 mA): VOUT still rises 40-70 mV/V above the knee, so the reference level moves the 1 % point.
  - from an `enable_sine` figure: VT+, VT−, hysteresis (mV) and EN_OUT chatter (extra crossings per switch, the mean over rising and falling switches), by the rule above.
  - from a `load_reg` figure: the VOUT change (mV) and output resistance (Ω) between the lowest and highest load both sweeps cover (the sim starts at 1 mA, the bench stops just under 20 mA), VOUT interpolated there, so neither side is extrapolated. The range is in the row label.
  - from a `load_tran` figure: the drop on the load step up and the overshoot on the step down; from a `line_tran` figure: the overshoot on the VIN step up and the drop on the step down. Each is the extreme of VOUT after the edge, within the edge's `window_us`, minus VOUT's time-mean from the window's start to the edge (signed, mV). Time-weighted, because Spectre writes few points where VOUT is flat. The measured load-step values agree with the bench's own `deviation` in `summary.json` (a test checks it). No settling time: not asked for.
  - from a `temp` figure: the span (mV) of VREF (or VOUT) over the measured temperature range, the sim interpolated at its ends, and the drift by the box method, span / (mean × temperature range), in ppm/°C.
  - from a `psrr` figure: PSRR at each of `psrr_freqs_hz`, interpolated in log frequency.
  - from an `iq` figure: the quiescent (enabled) and shutdown (disabled) current of each run at VIN = 1.8 V (µA), interpolated between the sweep points around it. Next to a point under the DMM floor it's an upper bound ("< …", with those points at the floor). The sim column is the total input's, "n/a" until the sims are exported, and "n/a" for the rails.
  - Nothing is made up. An edge that isn't in the capture is written as a bound ("> 4.50 ms"), and so is a sweep that stops before dropout ("< …"). A frequency outside the data is "n/a", and a PSRR next to a floor-limited point is "≥".

### PEX PSRR and IQ (`psrr.csv`, `iq_enabled.csv`, `iq_disabled.csv`)

These sims are PEX, TT, 27 °C, but they weren't exported from a maestro history like the others:

- **Netlist.** The `DC_op` and `PSRR` tests of `maestro_372b_jk` (the same `en_ldo_layout_tb` testbench, `tsmc180.scs` section TT), with the schematic `group_001_LDO` subcircuit replaced by its calibre (extracted) one from a June 2026 netlist of the taped-out layout. The ports match one for one. `load_switch` and `en_switch` are set to 0, which those two tests need to run. Run in Spectre 21.10 on caddy12 (`~/claude_ldo/pex/` there).
- **Check.** The extracted LDO at 1.8 V and a 100 µA load draws 32.19 µA, the same as the PEX IQ in the Milestone 3 report.
- **`iq_enabled.csv`, `iq_disabled.csv`:** DC sweeps of VIN, 1.4 to 1.9 V in 50 mV steps, with `ENABLE` at 1.8 V and at 0 V, and a 1.2 µA load: the AD2 scope's 1 MΩ on VOUT, which the measured iq runs also carry. Exported with `cadence/export_sims.ocn` (`'dc`, signals `-I:V0:p` and `vout`: the netlist saves the supply's terminal as `V0:p`, hence the figure's `sim_signal`).
- **`psrr.csv`:** AC, 10 Hz to 100 GHz at 20 points per decade, 1 mA load. The run saved every node (3.7 GB of PSF), more than `export_sims.ocn` could open, so `vcc` and `vout` were read straight from the PSF file and written in the script's layout (`dB20(vcc/vout)`, the same header). It is cut at 10 MHz, a decade past the last measured point; above about 100 MHz the sim shows the package and bond-wire resonance.

To redo them from a fresh extraction: run the tests on PEX in maestro (calibre first in the switch view list), set `load_switch = 0` and `en_switch = 0`, save only `vcc` and `vout` for the AC run, and export with `export_sims.ocn`.

### Still to export (PEX, TT)

The enable input current doesn't have a sim CSV yet. Its `exportJobs` line is in `cadence/export_sims.ocn` (`en_iin`), commented out: set the history folder, export, copy to `sim_results/`. The figure still needs adding:

```toml
[[figure]]
name = "enable_iin"
kind = "enable-startup"
title = "Enable, input current"
sim = "../sim_results/en_iin.csv"
sim_signal = "-I:/V0/PLUS"
measured_signal = "iin"
measured = "../char_results/20261202-193440_JAFWAK_enable-startup"
sim_label = "Simulation (tt)"
measured_label = "Measured (JAFWAK)"
sim_edges = [0.5000025, 0.30005]
window_us = [-1500, 17500]
```

## What it does to the data

Nothing: both curves are plotted exactly as they are in the files, with VOUT in absolute volts. Neither curve is shifted, scaled or aligned to meet the other, so a DC difference between simulation and measurement is visible. The axis never shows an offset like `+1.19`.

**Transients** need one choice, the time origin:
- **Measured:** t = 0 is the bench's trigger, the load-bank DIO edge or the enable edge, as saved in `waveform_<edge>.csv`.
- **Simulated:** t = 0 is the `sim_edges` time of the same edge.
- **What's plotted:** the measured trace is the bench's averaged `vout_v`, not its smoothed column.
- **Which capture:** each panel uses the finest measured capture that covers its whole span. line-tran saves a fast capture (`waveform_<edge>.csv`, about 0.8 ms) and a long one (`waveform_long_<edge>.csv`, about 20 ms). A span that no capture covers is refused rather than drawn short.
- **`sim_axis`:** `"shared"` (the default) puts both curves on one axis. `"own"` puts the sim on a right-hand axis with the same V/div, offset so the curves line up; both axes show real values, and the offset is printed on every panel. `"both"` writes the shared figure and a `<name>_own_axis` copy from the same entry. Use the own-axis figure to compare shapes when a DC offset between sim and measurement hides them.
  - **Transients:** the offset is the difference between the two pre-edge levels, one value per edge (from its main window), used in its zoom too.
  - **DC:** the offset is the mean of sim minus measured over the panel's measured points (the sim interpolated at them). A zoomed panel gets its own value, since it covers other points.
  - **The label** goes in the panel corner the curves leave empty. If every corner holds data, both axes get more headroom (keeping the V/div equal) until a top corner is free.
- **Where Spectre saved few points** (flat VOUT): the line runs to the panel edge from the nearest real sample beyond it, which is Spectre's own linear interpolation; no point is added.

## What it refuses

Each of these stops with a message and exit code 2, before any figure is written:

- **A malformed sim CSV:** a header that isn't Cadence's, not exactly 2 columns, a value that isn't a number, NaN, or an X that doesn't increase.
- **An unusable run:** invalid, simulated, partial, or a run of a different test from the figure's `kind`.
- **A mismatched pair:** a line-reg sim whose header load (`iload=`) is more than 10 % from the run's load.
- **A transient edge in the wrong place:** a sim VOUT just before a `sim_edges` time that isn't within 10 % of the measured VOUT before that edge (a load step while the LDO is off), or VOUT moving the wrong way (times swapped).
- **A transient run without its waveforms:** `waveform_rising.csv` / `waveform_falling.csv` missing, or a load-tran run with no loads in `summary.json`.
- **A wrong unit:** load-reg sim X that isn't in A, or temp-curve X that isn't in °C (K, for example).
- **An axis that loses data:** a `zoom_x` range with no data in it, or a `vout_range` that would cut data off.

## Style

- **Size:** every figure is 6.5 in wide, the report's text width. DC figures and transients without a zoom are 3.0 in tall; transients with a zoom are 2.6 in per row, so 5.2 in.
- **Look:** the same fonts, the same colours on every figure (Stanford's palette, as the slide deck: measured in Cardinal Red `#8C1515`, simulation in Lagunita teal `#007C92`), and 1-2-5 tick steps. Measured data is red: solid markers for DC (no white edge, which washes out a dense series at slide size), joined by a thin line on load-reg and psrr (a guide between the real points, nothing interpolated into the data), a thin line for transients. PSRR's legend is under the figure, as on the transient, temperature and iq figures. Simulation is a teal line.
- **Line regulation:** two panels, the whole sweep (a) and the regulation range `zoom_x` (b), at 1 mA (`line_reg_1mA`) and 20 mA (`line_reg_20mA`). Each curve's dropout point is marked (a diamond, a dotted line down at its VIN, "dropout … mV") by the same rule as the summary table, on any panel that contains it; a sweep that never reaches it gets no mark (the table gives the bound). A label that would run into the right-hand axis is moved back inside the panel, on a white box over the dotted lines.
- **Temperature:** the measured points are `temp-curve`'s `curve.csv`: one per 0.5 °C bin, the mean VREF (`measured_signal = "vref"`, the DMM at TP3) or VOUT (the AD2) of the runs in it, against the bin's mean TMP235 temperature. That is the board's temperature, not the die's. Two panels: the simulated range (a) and the measured one (b), with the legend under the figure.
- **Transients:** with a zoom, one row per edge (load step up / down, VIN up / down, enable on / off), each with its window and its zoom. Without one, the two edges side by side, the size of a DC figure. Time is in µs, or in ms for spans over 2 ms.
- **Heading:** `title` plus the test condition from the run's `summary.json`: VIN for load-reg and load-tran, load current for line-reg and line-tran, both for enable-startup, VIN for temp-curve (from its curve settings), the sine's frequency and range for enable-sine.
