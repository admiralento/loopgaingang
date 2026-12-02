# Report figures

Simulation (Cadence) and measurement (`ldo-bench` runs) on the same axes, for the report. This isn't part of the bench: it only reads files and never touches an instrument.

```
report/
├── make_figures.py   reads figures.toml, checks every input, draws the figures
├── figures.toml      which sim CSV goes with which measured run, one [[figure]] each
├── figures/          the output, committed: <name>.pdf (vector, for the report) and <name>.png (300 dpi)
├── tests/            tests for make_figures.py (run in the gate, `uv run poe verify`)
└── ruff.toml         the same lint / format rules as ldo_bench
```

## Drawing them

From `ldo_bench/` (the script runs in that uv environment, so there's nothing else to install):

```
uv run poe report-figures                       # every figure in figures.toml
uv run poe report-figures --only line_reg_1mA   # just one (repeatable)
```

Regenerating with unchanged inputs gives byte-identical PDFs, so only real changes show in git.

## Adding a figure

1. **Export the sim from Cadence** as CSV into `sim_results/`. It needs two columns, `<signal> (<params>) X` and `<signal> (<params>) Y`, like `/vout (iload=0.001) X,/vout (iload=0.001) Y`.
   - **Units:** X in A (load-reg) or V (line-reg), Y in V.
2. **Pick the measured run** in `char_results/`. It must be valid: not `_INVALID`, `_SIM` or `_PARTIAL`, and `"valid": true` in `summary.json`.
3. **Add a `[[figure]]` to `figures.toml`.** The keys are listed at the top of that file.
4. **Run `uv run poe report-figures`,** then commit `figures/`.

## What it does to the data

Nothing: both curves are plotted exactly as they are in the files, with VOUT in absolute volts. Neither curve is shifted, scaled or aligned to meet the other, so a DC difference between simulation and measurement is visible. The axis never shows an offset like `+1.19`.

## What it refuses

Each of these stops with a message and exit code 2, before any figure is written:

- **A malformed sim CSV:** a header that isn't Cadence's, not exactly 2 columns, a value that isn't a number, NaN, or an X that doesn't increase.
- **An unusable run:** invalid, simulated, partial, or a run of a different test from the figure's `kind`.
- **A mismatched pair:** a line-reg sim whose header load (`iload=`) is more than 10 % from the run's load.
- **A wrong unit:** load-reg sim X that isn't in A.
- **An axis that loses data:** a `zoom_vin` range with no data in it, or a `vout_range` that would cut data off.

## Style

Every figure is the same size: 6.5 × 3.0 in, the report's text width. Every figure uses the same fonts, the same colours (measured in blue markers, simulation as an orange line, the bench plots' own blue and orange), and 1-2-5 tick steps. Line-regulation figures have two panels: the whole sweep (a) and the regulation range `zoom_vin` (b). Their `vout_range` is the same, so the 1 mA and 20 mA figures can be compared directly. The heading is `title` plus the test condition read from the run's `summary.json` (VIN for load-reg, load current for line-reg).
