"""Report figures: each Cadence simulation overlaid on the bench run it is compared with.

Run from ldo_bench/ (it uses that uv environment; nothing else to install):

    uv run poe report-figures                  # every figure in report/figures.toml
    uv run poe report-figures --only load_reg  # one figure

What goes on each figure is listed in `figures.toml` (next to this script). Each entry names a sim
CSV (exported from Cadence: an "X" and a "Y" column) and a saved `ldo-bench` run folder. Both are
plotted exactly as they are: no offset, scaling or alignment is applied to either one, so any gap
between simulation and measurement shows. Every figure is written as PDF (vector, for the report)
and PNG (300 dpi) into `figures/`.

Bad input stops with a message and exit code 2. That covers a malformed CSV, a run that is invalid,
simulated or of a different test, and a sim at a different load from its run. Nothing is drawn
from data that doesn't pass.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import matplotlib

matplotlib.use("Agg")  # files only; works headless and on Windows

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.ticker import MaxNLocator
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

HERE = Path(__file__).resolve().parent
DEFAULT_MANIFEST = HERE / "figures.toml"

Kind = Literal["load-reg", "line-reg"]

# --- Style: one look for every figure in the report --------------------------------------------
WIDTH_IN, HEIGHT_IN = 6.5, 3.0  # the report's text width; every figure is the same size
DPI = 300
INK = "#1a1a1a"
INK_2 = "#4a4a4a"
GRID = "#dddddd"
# The same blue and orange as ldo_bench.plotting.SERIES, so the report matches the bench plots.
MEASURED_COLOR = "#2a78d6"
SIM_COLOR = "#eb6834"

STYLE = {
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.facecolor": "white",
    "font.family": "sans-serif",
    "font.size": 9,
    "axes.labelsize": 9,
    "axes.titlesize": 9.5,
    "axes.titleweight": "bold",
    "axes.titlelocation": "left",
    "axes.labelcolor": INK,
    "axes.edgecolor": INK_2,
    "axes.linewidth": 0.8,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.formatter.useoffset": False,  # absolute volts on the axis, never "+1.19" in the corner
    "grid.color": GRID,
    "grid.linewidth": 0.5,
    "xtick.labelsize": 8,
    "ytick.labelsize": 8,
    "xtick.color": INK_2,
    "ytick.color": INK_2,
    "legend.fontsize": 8,
    "legend.frameon": False,
    "lines.linewidth": 1.6,
    "pdf.fonttype": 42,  # TrueType in the PDF: text stays selectable and editable
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.03,
}

VOUT_LABEL = r"$V_{OUT}$ (V)"
X_LABELS: dict[str, str] = {"load-reg": r"$I_{LOAD}$ (mA)", "line-reg": r"$V_{IN}$ (V)"}
TICK_STEPS = [1, 2, 5, 10]  # ticks at 1-2-5 multiples only (no 2.5), so decimals match across figures


class ReportInputError(Exception):
    """An input file is missing, malformed or doesn't match its pair; the message says which."""


# --- The manifest (figures.toml) ---------------------------------------------------------------
class FigureSpec(BaseModel):
    """One figure: a sim CSV and the measured run it is compared with. Paths relative to figures.toml."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(pattern=r"^[A-Za-z0-9_-]+$", description="output file name, without extension")
    kind: Kind
    title: str = ""
    sim: Path
    measured: Path
    sim_label: str = "Simulation"
    measured_label: str = "Measured"
    zoom_vin: tuple[float, float] | None = Field(
        None, description="line-reg only: a second panel over this VIN range (V), e.g. in regulation"
    )
    vout_range: tuple[float, float] | None = Field(
        None,
        description="VOUT axis limits (V) of the main panel; the same on related figures to compare them",
    )

    @model_validator(mode="after")
    def _zoom(self) -> FigureSpec:
        if self.zoom_vin is not None:
            if self.kind != "line-reg":
                raise ValueError("zoom_vin is for line-reg figures only")
            lo, hi = self.zoom_vin
            if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                raise ValueError(f"zoom_vin must be [low, high] with low < high, got {self.zoom_vin}")
        if self.vout_range is not None and not self.vout_range[0] < self.vout_range[1]:
            raise ValueError(f"vout_range must be [low, high] with low < high, got {self.vout_range}")
        return self


class Manifest(BaseModel):
    """figures.toml: a list of [[figure]] tables, names unique."""

    model_config = ConfigDict(extra="forbid")

    figure: list[FigureSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Manifest:
        names = [f.name for f in self.figure]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"figure names must be unique: {', '.join(dupes)}")
        return self


def load_manifest(path: Path) -> list[FigureSpec]:
    """Read and validate figures.toml; the specs' paths are resolved against its folder."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        manifest = Manifest.model_validate(raw)
    except FileNotFoundError as e:
        raise ReportInputError(f"no manifest at {path}") from e
    except (tomllib.TOMLDecodeError, ValidationError) as e:
        raise ReportInputError(f"{path}: {e}") from e
    base = path.resolve().parent
    return [
        f.model_copy(update={"sim": base / f.sim, "measured": base / f.measured}) for f in manifest.figure
    ]


# --- Simulation: Cadence CSV export ------------------------------------------------------------
@dataclass(frozen=True)
class SimCurve:
    """One simulated waveform: x in the sweep's unit (A or V), y in V, x increasing."""

    signal: str  # e.g. "/vout"
    params: dict[str, str]  # from the header's parentheses, e.g. {"iload": "0.02"}
    x: np.ndarray
    y: np.ndarray


_HEADER = re.compile(r"^(?P<signal>[^()]+?)\s*(?:\((?P<params>[^()]*)\))?\s+(?P<axis>[XY])$")


def _parse_header(cell: str, axis: str, path: Path) -> tuple[str, dict[str, str]]:
    m = _HEADER.match(cell.strip())
    if not m or m["axis"] != axis:
        raise ReportInputError(f"{path}: header {cell!r} isn't a Cadence '<signal> (...) {axis}' column")
    params = {}
    for part in (m["params"] or "").split(","):
        if part.strip():
            key, sep, value = part.partition("=")
            if not sep:
                raise ReportInputError(f"{path}: can't read {part!r} in header {cell!r} as name=value")
            params[key.strip()] = value.strip()
    return m["signal"].strip(), params


def read_sim_csv(path: Path) -> SimCurve:
    """A two-column Cadence export ('<signal> (<params>) X', '<signal> (<params>) Y').

    Every value must be a finite number and X must increase strictly; anything else is an error.
    """
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
    except FileNotFoundError as e:
        raise ReportInputError(f"no sim file at {path}") from e
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 3:
        raise ReportInputError(f"{path}: needs a header and at least two points, has {len(rows)} rows")
    header, data = rows[0], rows[1:]
    if len(header) != 2:
        raise ReportInputError(f"{path}: expected 2 columns (X, Y), the header has {len(header)}")
    sig_x, params_x = _parse_header(header[0], "X", path)
    sig_y, params_y = _parse_header(header[1], "Y", path)
    if (sig_x, params_x) != (sig_y, params_y):
        raise ReportInputError(f"{path}: X and Y headers name different waveforms: {header}")
    values = np.empty((len(data), 2))
    for i, row in enumerate(data, start=2):
        if len(row) != 2:
            raise ReportInputError(f"{path}, line {i}: expected 2 values, got {len(row)}")
        try:
            values[i - 2] = [float(row[0]), float(row[1])]
        except ValueError as e:
            raise ReportInputError(f"{path}, line {i}: not a number: {row}") from e
    if not np.all(np.isfinite(values)):
        raise ReportInputError(f"{path}: has NaN or infinite values")
    x, y = values[:, 0], values[:, 1]
    if not np.all(np.diff(x) > 0):
        raise ReportInputError(f"{path}: X must increase strictly from row to row")
    return SimCurve(sig_x, params_x, x, y)


# --- Measurement: an ldo-bench run folder ------------------------------------------------------
@dataclass(frozen=True)
class MeasuredRun:
    """A valid, real (not simulated) ldo-bench run: x in A or V by kind, VOUT in V, sorted by x."""

    folder: Path
    test: str
    summary: dict
    x: np.ndarray
    vout: np.ndarray


_X_COLUMN = {"load-reg": "i_est_a", "line-reg": "vin_v"}


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ReportInputError(f"missing {path.name} in {path.parent}") from e
    except json.JSONDecodeError as e:
        raise ReportInputError(f"{path}: not valid JSON ({e})") from e


def read_run(folder: Path, kind: Kind) -> MeasuredRun:
    """Load a saved run for `kind`. Refuses invalid, partial and simulated runs, and other tests."""
    if not folder.is_dir():
        raise ReportInputError(f"no run folder at {folder}")
    for tag in ("_SIM", "_INVALID", "_PARTIAL"):
        if tag in folder.name:
            raise ReportInputError(f"{folder.name}: a {tag[1:]} run can't go in the report")
    meta, summary = _read_json(folder / "meta.json"), _read_json(folder / "summary.json")
    if meta.get("test") != kind:
        raise ReportInputError(f"{folder.name}: a {meta.get('test')!r} run, the figure needs {kind!r}")
    if meta.get("sim") is not False:
        raise ReportInputError(f"{folder.name}: meta.json doesn't say it was measured (sim = false)")
    if summary.get("valid") is not True:
        raise ReportInputError(f"{folder.name}: not a valid run: {summary.get('issues')}")
    try:
        with (folder / "data.csv").open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
    except FileNotFoundError as e:
        raise ReportInputError(f"missing data.csv in {folder}") from e
    xcol = _X_COLUMN[kind]
    try:
        x = np.array([float(r[xcol]) for r in rows])
        v = np.array([float(r["vout_v"]) for r in rows])
    except (KeyError, TypeError, ValueError) as e:
        raise ReportInputError(
            f"{folder.name}/data.csv: needs numeric {xcol} and vout_v columns ({e})"
        ) from e
    if len(x) < 2 or not (np.all(np.isfinite(x)) and np.all(np.isfinite(v))):
        raise ReportInputError(f"{folder.name}/data.csv: needs at least two finite points")
    order = np.argsort(x, kind="stable")
    return MeasuredRun(folder, kind, summary, x[order], v[order])


def check_pair(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> None:
    """Refuse pairs that don't describe the same conditions (as far as the files say)."""
    if spec.kind == "load-reg":
        if sim.x.min() < 0 or sim.x.max() > 1:
            raise ReportInputError(
                f"{spec.sim.name}: X should be the load current in A, got {sim.x.min():g} to {sim.x.max():g}"
            )
    else:
        if sim.x.min() < 0 or sim.x.max() > 10:
            raise ReportInputError(
                f"{spec.sim.name}: X should be VIN in V, got {sim.x.min():g} to {sim.x.max():g}"
            )
        iload = sim.params.get("iload")
        measured_i = run.summary.get("i_load_a")
        if iload is not None and measured_i is not None:
            try:
                sim_i = float(iload)
            except ValueError as e:
                raise ReportInputError(f"{spec.sim.name}: iload={iload!r} isn't a number") from e
            if not math.isclose(sim_i, float(measured_i), rel_tol=0.1):
                raise ReportInputError(
                    f"{spec.name}: the sim is at {sim_i * 1e3:g} mA but {run.folder.name} at "
                    f"{float(measured_i) * 1e3:.2f} mA"
                )


# --- Drawing -----------------------------------------------------------------------------------
def _conditions(kind: Kind, run: MeasuredRun) -> str:
    """The test condition from the measured run's own summary, for the figure's subtitle."""
    s = run.summary
    if kind == "load-reg" and isinstance(s.get("vin_set"), int | float):
        return rf"$V_{{IN}}$ = {s['vin_set']:.2f} V"
    if kind == "line-reg" and isinstance(s.get("i_load_a"), int | float):
        return rf"$I_{{LOAD}}$ = {s['i_load_a'] * 1e3:.1f} mA"
    return ""


def _draw(ax, spec: FigureSpec, sim: SimCurve, run: MeasuredRun, xlim: tuple[float, float] | None) -> None:
    scale = 1e3 if spec.kind == "load-reg" else 1.0  # A -> mA on the axis
    sx, sy, mx, my = sim.x * scale, sim.y, run.x * scale, run.vout
    if xlim is not None:
        sel_s = (sx >= xlim[0] - 1e-9) & (sx <= xlim[1] + 1e-9)
        sel_m = (mx >= xlim[0] - 1e-9) & (mx <= xlim[1] + 1e-9)
        if not sel_s.any() or not sel_m.any():
            raise ReportInputError(f"{spec.name}: zoom_vin {xlim} holds no simulated or no measured points")
        sx, sy, mx, my = sx[sel_s], sy[sel_s], mx[sel_m], my[sel_m]
    ax.plot(sx, sy, color=SIM_COLOR, label=spec.sim_label, zorder=2)
    ax.plot(
        mx, my, "o", ms=3.2, color=MEASURED_COLOR, mec="white", mew=0.5, label=spec.measured_label, zorder=3
    )
    ax.set_xlabel(X_LABELS[spec.kind])
    ax.set_ylabel(VOUT_LABEL)
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
    if xlim is not None:
        ax.set_xlim(*xlim)
    ax.legend(loc="best")


def make_figure(spec: FigureSpec, sim: SimCurve, run: MeasuredRun):
    """The figure for one pair; with zoom_vin, the whole sweep (a) next to the zoom (b)."""
    with plt.rc_context(STYLE):
        if spec.zoom_vin is None:
            fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
            _draw(ax, spec, sim, run, None)
            axes = [ax]
        else:
            fig, axes = plt.subplots(1, 2, figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
            _draw(axes[0], spec, sim, run, None)
            _draw(axes[1], spec, sim, run, spec.zoom_vin)
            axes[0].axvspan(*spec.zoom_vin, color=GRID, alpha=0.5, lw=0, zorder=0)
            axes[0].set_title("(a) Full sweep", fontweight="normal")
            axes[1].set_title("(b) In regulation", fontweight="normal")
            axes[1].get_legend().remove()  # one legend is enough
        if spec.vout_range is not None:
            lo, hi = spec.vout_range
            shown = [v for v in (sim.y, run.vout) if len(v)]
            if min(a.min() for a in shown) < lo or max(a.max() for a in shown) > hi:
                plt.close(fig)
                raise ReportInputError(f"{spec.name}: vout_range {spec.vout_range} would cut off data")
            axes[0].set_ylim(lo, hi)
        cond = _conditions(spec.kind, run)
        heading = "  ·  ".join(t for t in (spec.title, cond) if t)
        if heading:
            fig.suptitle(heading, x=0.01, ha="left", fontsize=10, fontweight="bold", color=INK)
    return fig


def save(fig, spec: FigureSpec, out_dir: Path) -> list[Path]:
    """<name>.pdf and <name>.png in out_dir. The PDF records its sources and no creation date,
    so regenerating unchanged data gives an identical file (no spurious git diffs)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    source = f"sim: {spec.sim.name}; measured: {spec.measured.name}"
    pdf, png = out_dir / f"{spec.name}.pdf", out_dir / f"{spec.name}.png"
    with plt.rc_context(STYLE):
        fig.savefig(pdf, metadata={"Title": spec.title or spec.name, "Subject": source, "CreationDate": None})
        fig.savefig(png, dpi=DPI, metadata={"Description": source})
    plt.close(fig)
    return [pdf, png]


def build(specs: list[FigureSpec], out_dir: Path) -> list[Path]:
    """Read, check and draw every spec. All inputs are checked before any file is written."""
    loaded = []
    for spec in specs:
        sim, run = read_sim_csv(spec.sim), read_run(spec.measured, spec.kind)
        check_pair(spec, sim, run)
        loaded.append((spec, sim, run))
    written = []
    for spec, sim, run in loaded:
        written += save(make_figure(spec, sim, run), spec, out_dir)
    return written


def main(argv: list[str] | None = None) -> int:
    """Command line: exit 0 when every figure is written, 2 on bad input (nothing written)."""
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="figures.toml to read")
    p.add_argument(
        "--out", type=Path, default=None, help="output folder (default: figures/ next to the manifest)"
    )
    p.add_argument(
        "--only", action="append", default=[], metavar="NAME", help="draw only this figure (repeatable)"
    )
    args = p.parse_args(argv)
    try:
        specs = load_manifest(args.manifest)
        if args.only:
            unknown = sorted(set(args.only) - {s.name for s in specs})
            if unknown:
                raise ReportInputError(f"no figure named {', '.join(unknown)} in {args.manifest}")
            specs = [s for s in specs if s.name in args.only]
        out = args.out or args.manifest.resolve().parent / "figures"
        written = build(specs, out)
    except ReportInputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for path in written:
        print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
