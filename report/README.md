# Report figures

Simulation (Cadence) and measurement (`ldo-bench` runs) on the same axes, for the report. This isn't part of the bench: it only reads files and never touches an instrument.

```
report/
├── make_figures.py   reads figures.toml, checks every input, draws the figures
├── figures.toml      which sim CSV goes with which measured run, one [[figure]] each
├── figures/          the output, committed: <name>.pdf (vector, for the report) and <name>.png (300 dpi)
├── tests/            tests for make_figures.py (run in the gate, `uv run poe verify`)
├── cadence/          export_sims.ocn: writes those CSVs from maestro results (runs in Cadence, on the server)
└── ruff.toml         the same lint / format rules as ldo_bench
```

## Drawing them

From `ldo_bench/` (the script runs in that uv environment, so there's nothing else to install):

```
uv run poe report-figures                       # every figure in figures.toml
uv run poe report-figures --only line_reg_1mA   # just one (repeatable)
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

Each CSV has an X and a Y column per signal, the same layout as Cadence's own "Export CSV". `make_figures.py` plots the figure's `sim_signal` (`/vout` by default), so extra signals in the file don't change the figure.

The script writes every time point Spectre saved, at full precision, and doesn't resample. A smoother curve needs a finer `maxstep` or strobe period in the simulation itself.

**Model libraries:** the script reads each run's netlist (`<psf>/../netlist/input.scs`) and writes its model includes into the CSV header as `modelFiles=file.scs:section,...`, as maestro's own export does. List mode prints them under `models:`. If it finds none, it says so, and that CSV can't be checked.

**Not verified:** Cadence isn't available here, so the script's list mode has run on your server but the export and the model reading haven't. If a function or path doesn't match your Virtuoso version, the error names it.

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
   - **Units:** X in A (load-reg), V (line-reg), °C (temp-curve) or s (load-tran, line-tran, enable-startup), Y in V.
   - **Transients:** one export can hold several events (`load_tran.csv` has the load steps and the enable). `sim_edges` picks the two edges a figure uses.
2. **Pick the measured run** in `char_results/`. It must be valid: not `_INVALID`, `_SIM` or `_PARTIAL`, and `"valid": true` in `summary.json`.
3. **Add a `[[figure]]` to `figures.toml`.** The keys are listed at the top of that file.
4. **Run `uv run poe report-figures`,** then commit `figures/`.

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
- **Look:** the same fonts, the same colours on every figure (the bench plots' own blue and orange), and 1-2-5 tick steps. Measured data is blue: markers for DC, a thin line for transients. Simulation is an orange line.
- **Line regulation:** two panels, the whole sweep (a) and the regulation range `zoom_x` (b). Both line-reg figures have the same `vout_range`, so the 1 mA and 20 mA figures can be compared directly.
- **Temperature:** the measured points are `temp-curve`'s `curve.csv`: one per 0.5 °C bin, the mean VREF (`measured_signal = "vref"`, the DMM at TP3) or VOUT (the AD2) of the runs in it, against the bin's mean TMP235 temperature. That is the board's temperature, not the die's. Two panels: the simulated range (a) and the measured one (b), with the legend under the figure.
- **Transients:** with a zoom, one row per edge (load step up / down, VIN up / down, enable on / off), each with its window and its zoom. Without one, the two edges side by side, the size of a DC figure. Time is in µs, or in ms for spans over 2 ms.
- **Heading:** `title` plus the test condition from the run's `summary.json`: VIN for load-reg and load-tran, load current for line-reg and line-tran, both for enable-startup, VIN for temp-curve (from its curve settings).
