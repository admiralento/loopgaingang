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
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import matplotlib

matplotlib.use("Agg")  # files only; works headless and on Windows

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.lines import Line2D
from matplotlib.text import Annotation
from matplotlib.ticker import MaxNLocator
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

HERE = Path(__file__).resolve().parent
DEFAULT_MANIFEST = HERE / "figures.toml"

Kind = Literal[
    "load-reg",
    "line-reg",
    "temp-curve",
    "psrr",
    "load-tran",
    "line-tran",
    "enable-startup",
    "enable-sine",
    "iq",
]
TRANSIENT_KINDS = ("load-tran", "line-tran", "enable-startup")
# Kinds that draw the measurement alone until their sim is exported (the sim column then reads n/a)
SIM_OPTIONAL_KINDS = ("iq", "psrr")
Quantity = Literal["vout", "vref", "iin"]
Span = tuple[float, float]

# --- Style: one look for every figure in the report --------------------------------------------
WIDTH_IN, HEIGHT_IN = 6.5, 3.0  # the report's text width; every figure is the same size
DPI = 300
INK = "#1a1a1a"
INK_2 = "#4a4a4a"
GRID = "#dddddd"
# Stanford's palette, as the slide deck's other plots: measured in Cardinal Red, simulation in
# Lagunita teal. (The bench's own run plots, ldo_bench.plotting.SERIES, stay blue and orange.)
MEASURED_COLOR = "#8c1515"
SIM_COLOR = "#007c92"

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
QUANTITY_TEX = {"vout": r"$V_{OUT}$", "vref": r"$V_{REF}$", "iin": r"$I_{IN}$"}
# The plotted unit of each quantity and the factor from the files' SI unit (V or A) to it.
QUANTITY_UNIT: dict[str, tuple[str, float]] = {"vout": ("V", 1.0), "vref": ("V", 1.0), "iin": ("mA", 1e3)}
PSRR_LABEL = "PSRR (dB)"
X_LABELS: dict[str, str] = {
    "load-reg": r"$I_{LOAD}$ (mA)",
    "line-reg": r"$V_{IN}$ (V)",
    "temp-curve": "Temperature (°C)",
    "psrr": "Frequency (Hz)",
    "load-tran": "Time from the load step",
    "line-tran": "Time from the VIN step",
    "enable-startup": "Time from the enable edge",
    "enable-sine": "EN_AIN (V)",
    "iq": r"$V_{IN}$ (V)",
}
# ldo-bench's edge names. load-tran: load step up (VOUT dips), load step down (VOUT rises).
# line-tran: VIN step up (VOUT rises), VIN step down. enable-startup: enable on (VOUT rises from 0),
# enable off (VOUT falls).
EDGES = ("rising", "falling")
VOUT_MOVES = {
    "load-tran": {"rising": "down", "falling": "up"},
    "line-tran": {"rising": "up", "falling": "down"},
    "enable-startup": {"rising": "up", "falling": "down"},
}
# DC figures with zoom_x: the two panel titles.
ZOOM_TITLES = {
    "line-reg": ("(a) Full sweep", "(b) In regulation"),
    "temp-curve": ("(a) Simulated range", "(b) Measured range"),
}
ROW_HEIGHT_IN = 2.6  # transient figures: one row per edge
# Kinds whose measured points are joined by a thin line (in x order), so the sweep reads as a curve.
# The line is only a guide between real points: nothing is interpolated into the data.
JOINED_KINDS = ("load-reg", "psrr")
JOIN_LW = 1.0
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
    sim: Path | None = Field(
        None, description="the sim CSV; needed by every kind but iq and psrr (whose sims can come later)"
    )
    sim_signal: str = Field("/vout", description="which signal of the sim export to plot")
    measured_signal: Quantity = Field(
        "vout",
        description="the measured quantity: VOUT, (temp-curve) VREF, the DMM's reading at TP3, or "
        "(enable-startup) IIN, the input current from waveform_<edge>_iin.csv. psrr figures always "
        "plot psrr_db and leave this at its default",
    )
    measured: Path
    measured_rails: list[Path] = Field(
        default_factory=list,
        description="iq only: more iq runs, each of one supply rail (series method, e.g. BGR_VDD), "
        "drawn beside the total",
    )
    sim_disabled: Path | None = Field(
        None, description="iq only: the sim CSV of the supply current with the LDO disabled"
    )
    sim_label: str = "Simulation"
    measured_label: str = "Measured"
    zoom_x: tuple[float, float] | None = Field(
        None,
        description="line-reg / temp-curve: a second panel over this x range (V or °C), e.g. in "
        "regulation, or the measured temperatures",
    )
    vout_range: tuple[float, float] | None = Field(
        None,
        description="VOUT axis limits (V) of the main panel; the same on related figures to compare them",
    )
    sim_edges: tuple[float, float] | None = Field(
        None,
        description="transients: time (s) in the sim of the rising edge, then of the falling edge "
        "(load-tran: load step up, step down; line-tran: VIN up, down; enable-startup: enable on, off). Each becomes "
        "t = 0 for its edge, as the bench's trigger is for the measurement",
    )
    window_us: Span | dict[Literal["rising", "falling"], Span] | None = Field(
        None, description="transients: time span (µs) around each edge; one pair, or one per edge"
    )
    zoom_us: Span | dict[Literal["rising", "falling"], Span] | None = Field(
        None, description="transients: a second column over this span (µs); one pair, or one per edge"
    )
    sim_input: str | None = Field(
        None,
        description="enable-sine only (and required there): the sim signal that is the comparator's "
        "input, EN_AIN (e.g. /en_analog); sim_signal is its output, EN_OUT",
    )
    sim_axis: Literal["shared", "own", "both"] = Field(
        "shared",
        description="'own' puts the sim on a right-hand axis with the same V/div, offset so the two "
        "line up (transients: the pre-edge levels; DC: the mean difference over the panel's measured "
        "points), printed on each panel: the shapes compare despite a DC offset, both axes stay "
        "absolute. 'both' writes the shared figure and a <name>_own_axis copy",
    )

    def spans(self, edge: str) -> list[Span]:
        """The time spans (µs) of this edge's panels: the window, then the zoom if there is one."""
        out = []
        for value in (self.window_us, self.zoom_us):
            if value is not None:
                out.append(value[edge] if isinstance(value, dict) else value)
        return out

    @model_validator(mode="after")
    def _zoom(self) -> FigureSpec:
        if self.kind != "iq":
            if self.sim is None and self.kind not in SIM_OPTIONAL_KINDS:
                raise ValueError(f"a {self.kind} figure needs a sim")
            if self.measured_rails or self.sim_disabled is not None:
                raise ValueError("measured_rails and sim_disabled are for iq figures only")
        else:
            if (self.sim is not None or self.sim_disabled is not None) and self.sim_signal == "/vout":
                raise ValueError("an iq sim needs sim_signal: the supply current's signal, not /vout")
            if self.sim_axis != "shared":
                raise ValueError("iq figures are drawn on a shared axis only (sim_axis = 'shared')")
            if self.vout_range is not None:
                raise ValueError("vout_range isn't used on iq figures (the axis is current)")
        if self.zoom_x is not None:
            if self.kind not in ZOOM_TITLES:
                raise ValueError("zoom_x is for line-reg and temp-curve figures only")
            lo, hi = self.zoom_x
            if not (math.isfinite(lo) and math.isfinite(hi) and lo < hi):
                raise ValueError(f"zoom_x must be [low, high] with low < high, got {self.zoom_x}")
        if self.measured_signal == "vref" and self.kind != "temp-curve":
            raise ValueError(
                "measured_signal = 'vref' is for temp-curve figures only (the run that reads VREF)"
            )
        if self.measured_signal == "iin" and self.kind != "enable-startup":
            raise ValueError(
                "measured_signal = 'iin' is for enable-startup figures only (the run that saves IIN)"
            )
        if self.measured_signal == "iin" and self.sim_axis != "shared":
            raise ValueError("measured_signal = 'iin' is drawn on a shared axis only (sim_axis = 'shared')")
        if (self.kind == "enable-sine") != (self.sim_input is not None):
            raise ValueError(
                "sim_input (the comparator's input signal) is for, and needed by, enable-sine figures"
            )
        if self.kind == "enable-sine" and (
            self.sim_axis != "shared" or self.measured_signal != "vout" or self.vout_range is not None
        ):
            raise ValueError(
                "enable-sine figures take no sim_axis, measured_signal or vout_range (both panels are "
                "EN_AIN and EN_OUT as measured, on shared axes)"
            )
        if self.kind == "psrr" and self.sim_axis != "shared":
            raise ValueError("psrr figures are drawn on a shared axis only (sim_axis = 'shared')")
        if self.kind == "psrr" and self.vout_range is not None:
            raise ValueError("vout_range isn't used on psrr figures (the axis is PSRR in dB)")
        if self.vout_range is not None and not self.vout_range[0] < self.vout_range[1]:
            raise ValueError(f"vout_range must be [low, high] with low < high, got {self.vout_range}")
        transient = self.kind in TRANSIENT_KINDS
        given = [k for k in ("sim_edges", "window_us", "zoom_us") if getattr(self, k) is not None]
        if self.sim_axis == "own" and self.vout_range is not None:
            raise ValueError("vout_range is for the shared axis; with sim_axis = 'own' the axes fit the data")
        if not transient:
            if given:
                raise ValueError(f"{', '.join(given)}: for transient figures only")
            return self
        if self.sim_edges is None or self.window_us is None:
            raise ValueError(f"{self.kind} figures need sim_edges and window_us")
        if self.vout_range is not None:
            raise ValueError("vout_range isn't used on transient figures (each panel scales to its edge)")
        for key in ("window_us", "zoom_us"):
            value = getattr(self, key)
            if isinstance(value, dict) and set(value) != set(EDGES):
                raise ValueError(f"{key} per edge needs both rising and falling, got {sorted(value)}")
        for edge in EDGES:
            for span in self.spans(edge):
                if not (span[0] < 0 < span[1]):
                    raise ValueError(
                        f"{edge}: a span must run from before the edge to after it (low < 0 < high), got {span}"
                    )
        if min(self.sim_edges) < 0 or self.sim_edges[0] == self.sim_edges[1]:
            raise ValueError(f"sim_edges must be two different times >= 0 s, got {self.sim_edges}")
        return self


OWN_AXIS_SUFFIX = "_own_axis"


def _expand(spec: FigureSpec) -> list[FigureSpec]:
    """sim_axis 'both': the shared figure under its own name, and the own-axis one as <name>_own_axis
    (without vout_range, which is for the shared axis)."""
    if spec.sim_axis != "both":
        return [spec]
    return [
        spec.model_copy(update={"sim_axis": "shared"}),
        spec.model_copy(update={"name": spec.name + OWN_AXIS_SUFFIX, "sim_axis": "own", "vout_range": None}),
    ]


DEFAULT_PSRR_FREQS_HZ = (100.0, 1e3, 1e4, 1e5, 1e6)
# [summary] keys that name one figure, and the kind that figure must be (line_reg may name several)
SUMMARY_SOURCES = (
    ("enable", "enable-startup"),
    ("enable_sine", "enable-sine"),
    ("psrr", "psrr"),
    ("load_reg", "load-reg"),
    ("load_tran", "load-tran"),
    ("line_tran", "line-tran"),
    ("temp", "temp-curve"),
    ("iq", "iq"),
)


class SummarySpec(BaseModel):
    """[summary]: a table of single numbers, each worked out the same way from the sim and the
    measured run of a figure already in the manifest (named here by its `name`)."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        "summary", pattern=r"^[A-Za-z0-9_-]+$", description="output file name, without extension"
    )
    title: str = "Simulation vs. measurement"
    sim_label: str = "Simulation"
    measured_label: str = "Measured"
    enable: str | None = Field(
        None,
        description="an enable-startup figure (VOUT): start-up time (EN edge to VOUT at 99 %), shutdown "
        "time (EN edge to VOUT at 10 %), and VOUT while enabled",
    )
    line_reg: str | list[str] | None = Field(
        None,
        description="a line-reg figure, or a list of them (one per load): dropout (VIN - VOUT where VOUT "
        "is 1 % below its value at 1.8 V)",
    )
    enable_sine: str | None = Field(
        None,
        description="an enable-sine figure: VT+, VT-, hysteresis and EN_OUT chatter (extra edges per switch)",
    )
    psrr: str | None = Field(None, description="a psrr figure: PSRR at each of psrr_freqs_hz")
    load_reg: str | None = Field(
        None,
        description="a load-reg figure: VOUT change over the loads both sweeps cover, and the output resistance",
    )
    load_tran: str | None = Field(
        None, description="a load-tran figure: the drop on the load step up, the overshoot on the step down"
    )
    line_tran: str | None = Field(
        None, description="a line-tran figure: the overshoot on the VIN step up, the drop on the step down"
    )
    temp: str | None = Field(
        None, description="a temp-curve figure: span over the measured range, and the drift (box method)"
    )
    iq: str | None = Field(
        None,
        description="an iq figure: quiescent (enabled) and shutdown (disabled) current of each run at "
        "VIN = 1.8 V",
    )
    psrr_freqs_hz: list[float] = Field(default_factory=lambda: list(DEFAULT_PSRR_FREQS_HZ), min_length=1)

    def line_regs(self) -> list[str]:
        """The line-reg figure names, as a list (line_reg may be one name or several)."""
        if self.line_reg is None:
            return []
        return [self.line_reg] if isinstance(self.line_reg, str) else list(self.line_reg)

    def sources(self) -> dict[str, str]:
        """{figure name: the kind it must be}, for the figures this table reads."""
        out = {name: "line-reg" for name in self.line_regs()}
        for key, kind in SUMMARY_SOURCES:
            if getattr(self, key) is not None:
                out[getattr(self, key)] = kind
        return out

    @model_validator(mode="after")
    def _something(self) -> SummarySpec:
        if not self.sources():
            keys = ", ".join(["line_reg"] + [k for k, _ in SUMMARY_SOURCES])
            raise ValueError(f"[summary] needs at least one of {keys}")
        if any(not (math.isfinite(f) and f > 0) for f in self.psrr_freqs_hz):
            raise ValueError(f"psrr_freqs_hz must be frequencies > 0 Hz, got {self.psrr_freqs_hz}")
        return self


class Manifest(BaseModel):
    """figures.toml: an optional same_models check, a list of [[figure]] tables, names unique
    (after sim_axis 'both' adds its _own_axis copy), and an optional [summary] table."""

    model_config = ConfigDict(extra="forbid")

    same_models: bool = Field(
        False,
        description="refuse to draw unless every sim records the same model library (modelFiles)",
    )
    figure: list[FigureSpec] = Field(min_length=1)
    summary: SummarySpec | None = None

    def figures(self) -> list[FigureSpec]:
        return [one for spec in self.figure for one in _expand(spec)]

    @model_validator(mode="after")
    def _unique(self) -> Manifest:
        names = [f.name for f in self.figures()]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"figure names must be unique: {', '.join(dupes)}")
        if self.summary is not None:
            if self.summary.name in names:
                raise ValueError(f"[summary] name {self.summary.name!r} is also a figure's name")
            by_name = {f.name: f for f in self.figure}
            for ref, kind in self.summary.sources().items():
                if ref not in by_name:
                    raise ValueError(f"[summary] names figure {ref!r}, which isn't in the manifest")
                if by_name[ref].kind != kind:
                    raise ValueError(
                        f"[summary] needs {ref!r} to be a {kind} figure, it is {by_name[ref].kind}"
                    )
                if by_name[ref].measured_signal == "iin":
                    raise ValueError(f"[summary] needs {ref!r} to plot a voltage (VOUT or VREF), not IIN")
        return self


def read_manifest(path: Path) -> Manifest:
    """Read and validate figures.toml."""
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        return Manifest.model_validate(raw)
    except FileNotFoundError as e:
        raise ReportInputError(f"no manifest at {path}") from e
    except (tomllib.TOMLDecodeError, ValidationError) as e:
        raise ReportInputError(f"{path}: {e}") from e


def load_manifest(path: Path) -> list[FigureSpec]:
    """The manifest's figures ('both' expanded), with paths resolved against its folder."""
    base = path.resolve().parent

    def at(p: Path | None) -> Path | None:
        return None if p is None else base / p

    return [
        f.model_copy(
            update={
                "sim": at(f.sim),
                "sim_disabled": at(f.sim_disabled),
                "measured": base / f.measured,
                "measured_rails": [base / r for r in f.measured_rails],
            }
        )
        for f in read_manifest(path).figures()
    ]


# --- Simulation: Cadence CSV export ------------------------------------------------------------
@dataclass(frozen=True)
class SimCurve:
    """One simulated waveform: x in the sweep's unit (A, V or s), y in V, x increasing."""

    signal: str  # e.g. "/vout"
    params: dict[str, str]  # from the header's parentheses, e.g. {"iload": "0.02"}
    x: np.ndarray
    y: np.ndarray
    # enable-sine: the comparator's input (sim_input, V) at the same x; empty otherwise
    ain: np.ndarray = field(default_factory=lambda: np.array([]))


_HEADER = re.compile(r"^(?P<signal>[^()]+?)\s*(?:\((?P<params>[^()]*)\))?\s+(?P<axis>[XY])$")


def _parse_header(cell: str, axis: str, path: Path) -> tuple[str, dict[str, str]]:
    m = _HEADER.match(cell.strip())
    if not m or m["axis"] != axis:
        raise ReportInputError(f"{path}: header {cell!r} isn't a Cadence '<signal> (...) {axis}' column")
    # "a=1,b=x,y,c=2": a value may itself be a comma-separated list (Cadence's modelFiles), so a
    # part without "=" continues the previous value; the first part must be name=value.
    params: dict[str, str] = {}
    key = None
    for part in (m["params"] or "").split(","):
        if not part.strip():
            continue
        name, sep, value = part.partition("=")
        if sep:
            key = name.strip()
            params[key] = value.strip()
        elif key is None:
            raise ReportInputError(f"{path}: can't read {part!r} in header {cell!r} as name=value")
        else:
            params[key] += "," + part.strip()
    return m["signal"].strip(), params


def _sim_table(path: Path) -> tuple[list[tuple[str, dict[str, str]]], list[list[str]]]:
    """The export's waveforms (signal, params), one per X / Y column pair, and its data rows."""
    try:
        with path.open(newline="", encoding="utf-8-sig") as fh:
            rows = list(csv.reader(fh))
    except FileNotFoundError as e:
        raise ReportInputError(f"no sim file at {path}") from e
    rows = [r for r in rows if any(c.strip() for c in r)]
    if len(rows) < 3:
        raise ReportInputError(f"{path}: needs a header and at least two points, has {len(rows)} rows")
    header, data = rows[0], rows[1:]
    if len(header) % 2:
        raise ReportInputError(
            f"{path}: expected pairs of columns (an X and a Y per signal), the header has {len(header)}"
        )
    waves = []
    for col in range(0, len(header), 2):
        wave_x = _parse_header(header[col], "X", path)
        wave_y = _parse_header(header[col + 1], "Y", path)
        if wave_x != wave_y:
            raise ReportInputError(
                f"{path}: X and Y headers name different waveforms: {header[col : col + 2]}"
            )
        if wave_x[0] in (w[0] for w in waves):
            raise ReportInputError(f"{path}: signal {wave_x[0]} appears twice")
        waves.append(wave_x)
    for i, row in enumerate(data, start=2):
        if len(row) != len(header):
            raise ReportInputError(f"{path}, line {i}: expected {len(header)} values, got {len(row)}")
    return waves, data


def sim_signals(path: Path) -> list[str]:
    """The signals in a sim export, in column order."""
    return [signal for signal, _ in _sim_table(path)[0]]


def read_sim_csv(path: Path, signal: str = "/vout") -> SimCurve:
    """One signal from a Cadence CSV export: an X and a Y column per signal, headed
    '<signal> (<params>) X', '<signal> (<params>) Y' (the params are optional).

    A trace shorter than the others is padded with empty cells, which are skipped; a row with
    only one of its X and Y is an error. Every value must be a finite number and X must increase
    strictly; anything else is an error.
    """
    waves, data = _sim_table(path)
    names = [w[0] for w in waves]
    if signal not in names:
        raise ReportInputError(f"{path}: no signal {signal!r} (it has {', '.join(names)})")
    col = 2 * names.index(signal)
    points = []
    for i, row in enumerate(data, start=2):
        cx, cy = row[col].strip(), row[col + 1].strip()
        if not cx and not cy:
            continue
        if not cx or not cy:
            raise ReportInputError(f"{path}, line {i}: {signal} has half a point: {row[col : col + 2]}")
        try:
            points.append((float(cx), float(cy)))
        except ValueError as e:
            raise ReportInputError(f"{path}, line {i}: not a number: {row[col : col + 2]}") from e
    if len(points) < 2:
        raise ReportInputError(f"{path}: {signal} needs at least two points, has {len(points)}")
    values = np.array(points)
    if not np.all(np.isfinite(values)):
        raise ReportInputError(f"{path}: {signal} has NaN or infinite values")
    x, y = values[:, 0], values[:, 1]
    if not np.all(np.diff(x) > 0):
        raise ReportInputError(f"{path}: {signal}'s X must increase strictly from row to row")
    return SimCurve(signal, waves[names.index(signal)][1], x, y)


def read_sim_for(spec: FigureSpec) -> SimCurve:
    """The figure's sim signal (sim_signal, default /vout) from its sim file. enable-sine: with
    sim_input as `ain`, at the output's times (linear between the input's own samples, as Spectre
    interpolates; the same samples when both share an X column, as an export of one run does)."""
    out = read_sim_csv(spec.sim, spec.sim_signal)
    if spec.sim_input is None:
        return out
    inp = read_sim_csv(spec.sim, spec.sim_input)
    if inp.x[0] > out.x[0] or inp.x[-1] < out.x[-1]:
        raise ReportInputError(
            f"{spec.sim.name}: {spec.sim_input} ({inp.x[0]:g} to {inp.x[-1]:g} s) doesn't cover "
            f"{spec.sim_signal} ({out.x[0]:g} to {out.x[-1]:g} s)"
        )
    same = len(inp.x) == len(out.x) and np.array_equal(inp.x, out.x)
    ain = inp.y if same else np.interp(out.x, inp.x, inp.y)
    return SimCurve(out.signal, out.params, out.x, out.y, ain)


# --- Measurement: an ldo-bench run folder ------------------------------------------------------
@dataclass(frozen=True)
class MeasuredRun:
    """A valid, real (not simulated) ldo-bench run.

    DC tests: x in A or V by kind and VOUT in V, sorted by x. Transients: `edges` maps "rising" /
    "falling" to the edge's captures, each (t in s from the trigger, averaged VOUT in V), finest
    first: waveform_<edge>.csv, then waveform_long_<edge>.csv if the run saved one (line-tran);
    x and vout are empty.
    """

    folder: Path
    test: str
    summary: dict
    x: np.ndarray
    vout: np.ndarray
    meta: dict = field(default_factory=dict)
    edges: dict[str, list[tuple[np.ndarray, np.ndarray]]] = field(default_factory=dict)
    # psrr: True where the bench's floor_limited column says the point is only a lower bound (the
    # VOUT ripple was at the meter's floor). Same order as x; empty for other kinds.
    floor_limited: np.ndarray = field(default_factory=lambda: np.array([], dtype=bool))
    # enable-sine: x is t (s), vout is EN_OUT (V) and ain is EN_AIN (V), from waveform.csv
    ain: np.ndarray = field(default_factory=lambda: np.array([]))


# DC tests: the file with the points, and its x column. temp-curve: one row per temperature bin,
# the mean of the runs in it (temp_c is the bin's mean TMP235 temperature, vout_v its mean VOUT).
# psrr: one row per frequency (Hz), psrr_db in dB.
_DC_DATA = {
    "load-reg": ("data.csv", "i_est_a"),
    "line-reg": ("data.csv", "vin_v"),
    "temp-curve": ("curve.csv", "temp_c"),
    "psrr": ("data.csv", "frequency_hz"),
}


def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise ReportInputError(f"missing {path.name} in {path.parent}") from e
    except json.JSONDecodeError as e:
        raise ReportInputError(f"{path}: not valid JSON ({e})") from e


def _checked_run(folder: Path, kind: Kind) -> tuple[dict, dict]:
    """(meta.json, summary.json) of a run folder. Refuses invalid, partial and simulated runs, and
    runs of another test."""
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
    return meta, summary


def read_run(folder: Path, kind: Kind, quantity: str = "vout") -> MeasuredRun:
    """Load a saved run for `kind`. Refuses invalid, partial and simulated runs, and other tests.

    quantity: the measured column, "vout" (vout_v), "vref" (vref_v, temp-curve only) or "iin"
    (iin_a from waveform_<edge>_iin.csv, enable-startup only). The run's values land in
    MeasuredRun.vout (or its edges) either way. psrr runs always read psrr_db (dB).
    """
    meta, summary = _checked_run(folder, kind)
    if kind in TRANSIENT_KINDS:
        return _read_transient(folder, kind, summary, quantity)
    if kind == "enable-sine":
        t, ain = _read_capture(folder, "waveform.csv", "en_ain_v")
        _, out = _read_capture(folder, "waveform.csv", "en_out_v")
        return MeasuredRun(folder, kind, summary, t, out, meta, ain=ain)
    data_file, xcol = _DC_DATA[kind]
    ycol = "psrr_db" if kind == "psrr" else f"{quantity}_v"
    try:
        with (folder / data_file).open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
    except FileNotFoundError as e:
        raise ReportInputError(f"missing {data_file} in {folder}") from e
    try:
        x = np.array([float(r[xcol]) for r in rows])
        v = np.array([float(r[ycol]) for r in rows])
    except (KeyError, TypeError, ValueError) as e:
        raise ReportInputError(
            f"{folder.name}/{data_file}: needs numeric {xcol} and {ycol} columns ({e})"
        ) from e
    if len(x) < 2 or not (np.all(np.isfinite(x)) and np.all(np.isfinite(v))):
        raise ReportInputError(f"{folder.name}/{data_file}: needs at least two finite points")
    order = np.argsort(x, kind="stable")
    floor = np.array([], dtype=bool)
    if kind == "psrr":
        if np.any(x <= 0):
            raise ReportInputError(f"{folder.name}/{data_file}: {xcol} must be > 0 Hz")
        flags = [str(r.get("floor_limited", "")).strip() for r in rows]
        if any(f not in ("True", "False") for f in flags):
            raise ReportInputError(
                f"{folder.name}/{data_file}: floor_limited must be True or False on every row"
            )
        floor = np.array([f == "True" for f in flags])[order]
    return MeasuredRun(folder, kind, summary, x[order], v[order], meta, floor_limited=floor)


def read_run_for(spec: FigureSpec) -> MeasuredRun:
    """The figure's measured run, with its measured_signal."""
    return read_run(spec.measured, spec.kind, spec.measured_signal)


def _read_capture(folder: Path, name: str, ycol: str = "vout_v") -> tuple[np.ndarray, np.ndarray]:
    """(t_s, ycol) from one waveform CSV: finite, at least two points, t increasing."""
    path = folder / name
    try:
        with path.open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        t = np.array([float(r["t_s"]) for r in rows])
        v = np.array([float(r[ycol]) for r in rows])
    except FileNotFoundError as e:
        raise ReportInputError(f"missing {name} in {folder}") from e
    except (KeyError, TypeError, ValueError) as e:
        raise ReportInputError(f"{folder.name}/{name}: needs numeric t_s and {ycol} columns ({e})") from e
    if len(t) < 2 or not (np.all(np.isfinite(t)) and np.all(np.isfinite(v))):
        raise ReportInputError(f"{folder.name}/{name}: needs at least two finite points")
    if not np.all(np.diff(t) > 0):
        raise ReportInputError(f"{folder.name}/{name}: t_s must increase")
    return t, v


def capture_for(
    spec: FigureSpec, run: MeasuredRun, edge: str, span_us: Span
) -> tuple[np.ndarray, np.ndarray]:
    """The finest measured capture of `edge` that covers span_us (µs) end to end."""
    lo, hi = span_us[0] * 1e-6, span_us[1] * 1e-6
    for t, v in run.edges[edge]:
        if t[0] <= lo and t[-1] >= hi:
            return t, v
    have = ", ".join(f"{t[0] * 1e6:.0f} to {t[-1] * 1e6:.0f} µs" for t, _ in run.edges[edge])
    raise ReportInputError(f"{spec.name}: no measured {edge} capture covers {span_us} µs (have {have})")


def _read_transient(folder: Path, kind: Kind, summary: dict, quantity: str = "vout") -> MeasuredRun:
    """Both edges' averaged VOUT (the bench's vout_v column; load-tran also saves a smoothed one,
    which isn't used) from waveform_<edge>.csv and, if saved, waveform_long_<edge>.csv. load-tran /
    line-tran: each edge's loads / VIN levels must be in summary.json.

    quantity "iin" (enable-startup): the input current iin_a (A) from waveform_<edge>_iin.csv
    instead, as the bench saved it (not smoothed)."""
    edges = {}
    for edge in EDGES:
        info = (summary.get("edges") or {}).get(edge)
        if not isinstance(info, dict):
            raise ReportInputError(f"{folder.name}/summary.json: no {edge} edge")
        needs = {"load-tran": ("i_from", "i_to"), "line-tran": ("vin_from", "vin_to")}.get(kind, ())
        if not all(isinstance(info.get(k), int | float) for k in needs):
            raise ReportInputError(f"{folder.name}/summary.json: the {edge} edge has no {' / '.join(needs)}")
        if quantity == "iin":
            edges[edge] = [_read_capture(folder, f"waveform_{edge}_iin.csv", "iin_a")]
            continue
        captures = [_read_capture(folder, f"waveform_{edge}.csv")]
        if (folder / f"waveform_long_{edge}.csv").exists():
            captures.append(_read_capture(folder, f"waveform_long_{edge}.csv"))
        edges[edge] = captures
    empty = np.array([])
    return MeasuredRun(folder, kind, summary, empty, empty, edges=edges)


def _with_neighbours(t: np.ndarray, lo: float, hi: float) -> np.ndarray:
    """Mask of t within [lo, hi], plus the nearest sample beyond each end. Spectre writes few points
    where VOUT is flat, so without those neighbours a line could stop short of the panel edge; the
    panel's limits clip them. Between two real samples the line is Spectre's own interpolation."""
    first = max(int(np.searchsorted(t, lo, side="right")) - 1, 0)
    last = min(int(np.searchsorted(t, hi, side="left")), len(t) - 1)
    sel = np.zeros(len(t), dtype=bool)
    sel[first : last + 1] = True
    return sel


def sim_edge(spec: FigureSpec, sim: SimCurve, edge: str) -> tuple[np.ndarray, np.ndarray]:
    """The sim around one edge: (t in s from it, VOUT in V) over the edge's window, with neighbours."""
    assert spec.sim_edges is not None
    t0 = spec.sim_edges[EDGES.index(edge)]
    window = spec.spans(edge)[0]
    lo, hi = (w * 1e-6 for w in window)
    t = sim.x - t0
    sel = _with_neighbours(t, lo, hi)
    if not (np.any(t[sel] <= 0) and np.any((t[sel] > 0) & (t[sel] <= hi))):
        raise ReportInputError(
            f"{spec.name}: the sim has no samples on both sides of its {edge} edge at {t0:g} s "
            f"(up to {window[1]:g} µs after it)"
        )
    return t[sel], sim.y[sel]


def _check_transient(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> None:
    """sim_edges must point at the right events in the sim. Two checks per edge:

    - VOUT just before the sim's edge is within 10 % (of the measured VOUT's full scale) of the
      measured VOUT before its edge: catches a load step placed while the LDO is off, or an enable
      edge placed while it is already on.
    - VOUT moves the way that edge moves it (VOUT_MOVES): catches swapped or misplaced times.
    """
    assert spec.sim_edges is not None
    if sim.x.max() > 1e3:
        raise ReportInputError(f"{spec.sim.name}: X should be time in s, goes up to {sim.x.max():g}")
    for edge in EDGES:
        t0 = spec.sim_edges[EDGES.index(edge)]
        t, v = sim_edge(spec, sim, edge)
        before, after = v[t <= 0][-1], v[t > 0]
        mt, mv = run.edges[edge][0]
        measured_before = float(np.mean(mv[mt < 0])) if np.any(mt < 0) else float(mv[0])
        full_scale = float(np.max(np.abs(mv)))
        what = spec.measured_signal.upper()
        unit, k = QUANTITY_UNIT[spec.measured_signal]
        if abs(before - measured_before) > 0.1 * full_scale:
            raise ReportInputError(
                f"{spec.name}: sim {what} is {before * k:.3f} {unit} just before its {edge} edge at {t0:g} s, "
                f"the measured run {measured_before * k:.3f} {unit}: not the same state (is sim_edges right?)"
            )
        down, up = before - after.min(), after.max() - before
        moved = "up" if up > down else "down"
        if moved != VOUT_MOVES[spec.kind][edge]:
            raise ReportInputError(
                f"{spec.name}: the sim's {edge} edge at {t0:g} s moves {what} {moved}; that edge moves it "
                f"{VOUT_MOVES[spec.kind][edge]} (sim_edges swapped?)"
            )


def check_pair(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> None:
    """Refuse pairs that don't describe the same conditions (as far as the files say)."""
    if spec.kind in TRANSIENT_KINDS:
        _check_transient(spec, sim, run)
        if spec.kind == "line-tran":
            _check_iload(spec, sim, run)
    elif spec.kind == "enable-sine":
        _check_sine(spec, sim, run)
    elif spec.kind == "temp-curve":
        if sim.x.min() < -100 or sim.x.max() > 250:
            raise ReportInputError(
                f"{spec.sim.name}: X should be the temperature in °C, got {sim.x.min():g} to {sim.x.max():g}"
            )
    elif spec.kind == "psrr":
        if sim.x.min() <= 0 or sim.x.max() > 1e10:
            raise ReportInputError(
                f"{spec.sim.name}: X should be the frequency in Hz, got {sim.x.min():g} to {sim.x.max():g}"
            )
        if np.max(np.abs(sim.y)) > 200:
            raise ReportInputError(
                f"{spec.sim.name}: Y should be PSRR in dB, goes to {np.max(np.abs(sim.y)):g} (a ratio, not dB20?)"
            )
        _check_iload(spec, sim, run)
    elif spec.kind == "load-reg":
        if sim.x.min() < 0 or sim.x.max() > 1:
            raise ReportInputError(
                f"{spec.sim.name}: X should be the load current in A, got {sim.x.min():g} to {sim.x.max():g}"
            )
    else:
        if sim.x.min() < 0 or sim.x.max() > 10:
            raise ReportInputError(
                f"{spec.sim.name}: X should be VIN in V, got {sim.x.min():g} to {sim.x.max():g}"
            )
        _check_iload(spec, sim, run)


SINE_VT_TOLERANCE_V = 0.005  # waveform.csv's thresholds vs summary.json's (the mean over every capture)


def _check_sine(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> None:
    """enable-sine: a sine run of EN_OUT (not a square or VOUT one), at the sim's frequency, whose
    saved waveform gives the thresholds its summary.json records (within SINE_VT_TOLERANCE_V)."""
    s = run.summary
    if s.get("shape") != "sine":
        raise ReportInputError(
            f"{run.folder.name}: a {s.get('shape')!r} run; the figure needs a sine one (enable-sine --shape sine)"
        )
    if s.get("output") != "en_out":
        raise ReportInputError(f"{run.folder.name}: measures {s.get('output')!r}; the figure compares EN_OUT")
    f_run = s.get("frequency")
    if not isinstance(f_run, int | float) or f_run <= 0:
        raise ReportInputError(f"{run.folder.name}/summary.json: no input frequency")
    if sim.x.max() > 1e3:
        raise ReportInputError(f"{spec.sim.name}: X should be time in s, goes up to {sim.x.max():g}")
    f_sim = 1 / _sine_period(sim.x, sim.ain, spec.sim.name)
    if not math.isclose(f_sim, f_run, rel_tol=0.05):
        raise ReportInputError(
            f"{spec.name}: the sim's input is a {f_sim / 1e3:.3g} kHz sine, the run's {f_run / 1e3:.3g} kHz"
        )
    measured = sine_thresholds(run.x, run.ain, run.vout, f_run, run.folder.name)
    for key, got in (("vt_rise", measured.vt_rise), ("vt_fall", measured.vt_fall)):
        want = (s.get(key) or {}).get("mean")
        if not isinstance(want, int | float) or abs(got - want) > SINE_VT_TOLERANCE_V:
            raise ReportInputError(
                f"{run.folder.name}: waveform.csv gives {key} = {got * 1e3:.1f} mV, summary.json "
                f"{want if want is None else f'{want * 1e3:.1f} mV'}: not the same run?"
            )
    sim_thresholds(sim, f_run, spec.sim.name)  # the sim's thresholds can be found


def _check_iload(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> None:
    """line-reg / line-tran: the sim's iload (from its header) within 10 % of the run's load, when
    both record one."""
    iload = sim.params.get("iload")
    measured_i = run.summary.get("i_load_a")
    if iload is None or measured_i is None:
        return
    try:
        sim_i = float(iload)
    except ValueError as e:
        raise ReportInputError(f"{spec.sim.name}: iload={iload!r} isn't a number") from e
    if not math.isclose(sim_i, float(measured_i), rel_tol=0.1):
        raise ReportInputError(
            f"{spec.name}: the sim is at {sim_i * 1e3:g} mA but {run.folder.name} at "
            f"{float(measured_i) * 1e3:.2f} mA"
        )


# --- enable-sine: comparator thresholds ---------------------------------------------------------
@dataclass(frozen=True)
class SineThresholds:
    """A comparator's thresholds (V) from its sine input and its output, by one rule on both sides.

    The output's switches come in bursts (one per input half-cycle): its midpoint crossings closer
    together than an eighth of the input's period. The first crossing of each burst is the switch;
    the input there (interpolated between samples) is a threshold, VT+ when the output rises and VT-
    when it falls, each the mean over its bursts. Any further crossings in a burst are chatter.
    """

    vt_rise: float  # V, mean over the rising switches
    vt_fall: float  # V, mean over the falling switches
    chatter: float  # extra output crossings per switch (0: one clean crossing each)
    n_rise: int
    n_fall: int
    t_first_rise: float  # s, the first rising switch

    @property
    def hysteresis(self) -> float:
        """VT+ - VT- (V)."""
        return self.vt_rise - self.vt_fall


def _sine_period(t: np.ndarray, ain: np.ndarray, what: str = "the input") -> float:
    """The input sine's period (s): the median time between its upward passes through its midpoint
    (with a band of 10 % of its swing, so noise doesn't count as a pass). Needs two passes."""
    lo, hi = float(ain.min()), float(ain.max())
    mid, band = (lo + hi) / 2, 0.1 * (hi - lo)
    state = np.where(ain > mid + band, 1, np.where(ain < mid - band, -1, 0))
    idx = np.nonzero(state)[0]
    up = idx[1:][(state[idx[1:]] == 1) & (state[idx[:-1]] == -1)]
    if len(up) < 2 or hi - lo <= 0:
        raise ReportInputError(f"{what}: the input isn't a sine with two full cycles")
    return float(np.median(np.diff(t[up])))


def sine_thresholds(
    t: np.ndarray, ain: np.ndarray, out: np.ndarray, frequency: float | None = None, what: str = "the data"
) -> SineThresholds:
    """VT+, VT-, chatter (SineThresholds) of a comparator from t (s), its input ain and output out (V).
    frequency (Hz): the input's; found from ain if None. The output's midpoint is halfway between
    its lowest and highest sample."""
    period = 1 / frequency if frequency else _sine_period(t, ain, what)
    mid = (float(out.min()) + float(out.max())) / 2
    above = out > mid
    i = np.nonzero(above[1:] != above[:-1])[0] + 1  # out crosses mid between i - 1 and i
    if len(i) == 0:
        raise ReportInputError(f"{what}: the output never switches")
    frac = (mid - out[i - 1]) / (out[i] - out[i - 1])
    t_x = t[i - 1] + frac * (t[i] - t[i - 1])
    v_x = ain[i - 1] + frac * (ain[i] - ain[i - 1])
    rising = above[i]
    starts = np.concatenate([[0], np.nonzero(np.diff(t_x) > period / 8)[0] + 1])
    first_rise = starts[rising[starts]]
    first_fall = starts[~rising[starts]]
    if not len(first_rise) or not len(first_fall):
        raise ReportInputError(f"{what}: the output doesn't switch both ways")
    return SineThresholds(
        vt_rise=float(np.mean(v_x[first_rise])),
        vt_fall=float(np.mean(v_x[first_fall])),
        chatter=(len(i) - len(starts)) / len(starts),
        n_rise=len(first_rise),
        n_fall=len(first_fall),
        t_first_rise=float(t_x[first_rise[0]]),
    )


def sim_thresholds(sim: SimCurve, frequency: float, what: str = "the sim") -> SineThresholds:
    """sine_thresholds() of an enable-sine sim, from one input period after its start: the first
    cycle holds the start-up (EN_OUT glitches while the circuit powers up)."""
    keep = sim.x >= sim.x[0] + 1 / frequency
    return sine_thresholds(sim.x[keep], sim.ain[keep], sim.y[keep], frequency, what)


# --- Drawing -----------------------------------------------------------------------------------
def _conditions(kind: Kind, run: MeasuredRun) -> str:
    """The test condition from the measured run's own summary, for the figure's subtitle."""
    s = run.summary
    if kind == "load-reg" and isinstance(s.get("vin_set"), int | float):
        return rf"$V_{{IN}}$ = {s['vin_set']:.2f} V"
    if kind == "line-reg" and isinstance(s.get("i_load_a"), int | float):
        return rf"$I_{{LOAD}}$ = {s['i_load_a'] * 1e3:.1f} mA"
    if kind == "psrr":
        parts = []
        if isinstance(s.get("vin_dc_v"), int | float):
            parts.append(rf"$V_{{IN}}$ = {s['vin_dc_v']:.2f} V")
        if isinstance(s.get("i_load_a"), int | float):
            parts.append(rf"$I_{{LOAD}}$ = {s['i_load_a'] * 1e3:.1f} mA")
        if isinstance(s.get("amplitude_v"), int | float):
            parts.append(f"{s['amplitude_v'] * 1e3:.0f} mV ripple")
        return "  ·  ".join(parts)
    if kind == "enable-sine":
        parts = []
        if isinstance(s.get("frequency"), int | float):
            parts.append(f"{s['frequency'] / 1e3:g} kHz sine")
        if isinstance(s.get("sine_low"), int | float) and isinstance(s.get("sine_high"), int | float):
            parts.append(f"EN_AIN {s['sine_low']:g} to {s['sine_high']:g} V")
        return "  ·  ".join(parts)
    vin = (run.meta.get("curve_settings") or {}).get("vin")
    if kind == "temp-curve" and isinstance(vin, int | float):
        return rf"$V_{{IN}}$ = {vin:.2f} V"
    parts = []
    if kind in ("load-tran", "enable-startup") and isinstance(s.get("vin"), int | float):
        parts.append(rf"$V_{{IN}}$ = {s['vin']:.2f} V")
    if kind in ("enable-startup", "line-tran") and isinstance(s.get("i_load_a"), int | float):
        parts.append(rf"$I_{{LOAD}}$ = {s['i_load_a'] * 1e3:.1f} mA")
    return "  ·  ".join(parts)


def _edge_title(kind: Kind, run: MeasuredRun, edge: str) -> str:
    """'Load step up, 1 → 20 mA' or 'VIN step up, 1.75 → 1.85 V' (measured, from the run's summary),
    or 'Enable on'."""
    if kind == "enable-startup":
        return "Enable on (startup)" if edge == "rising" else "Enable off"
    info = run.summary["edges"][edge]
    if kind == "line-tran":
        word = "up" if edge == "rising" else "down"
        return rf"$V_{{IN}}$ step {word}, {info['vin_from']:.2f} → {info['vin_to']:.2f} V"
    word = "up" if edge == "rising" else "down"
    return f"Load step {word}, {info['i_from'] * 1e3:.0f} → {info['i_to'] * 1e3:.0f} mA"


def _num(x: float) -> str:
    """A number for a title, with a typographic minus (U+2212) like the tick labels."""
    return f"{x:g}".replace("-", "\u2212")


def _time_unit(span_us: Span) -> tuple[str, float]:
    """('ms', 1e-3) for spans over 2 ms, else ('µs', 1): the axis unit and the µs -> unit factor."""
    return ("ms", 1e-3) if span_us[1] - span_us[0] > 2000 else ("µs", 1.0)


def _sim_line_label(spec: FigureSpec) -> str:
    return f"{spec.sim_label}, right axis" if spec.sim_axis == "own" else spec.sim_label


def _draw_edge(ax, spec: FigureSpec, sim: SimCurve, run: MeasuredRun, edge: str, span_us: Span) -> None:
    """One edge over span_us: the sim as a line, the measured averaged VOUT as a thinner line.

    sim_axis "own": the sim goes on a right-hand axis. Both axes span the same voltage (same V/div),
    the right one offset by d = sim VOUT just before the edge minus the measured mean before it, so
    the two pre-edge levels sit at the same height. The values on both axes are the real ones and d
    is printed in the panel.
    """
    unit, k = _time_unit(span_us)
    st, sv = sim_edge(spec, sim, edge)
    mt, mv = capture_for(spec, run, edge, span_us)
    st, mt = st * 1e6, mt * 1e6  # µs
    y_unit, y_k = QUANTITY_UNIT[spec.measured_signal]  # A -> mA for IIN; V stays V
    sv, mv = sv * y_k, mv * y_k
    m_sel = (mt >= span_us[0]) & (mt <= span_us[1])
    s_in = (st >= span_us[0]) & (st <= span_us[1])
    if not s_in.any() or not m_sel.any():
        raise ReportInputError(f"{spec.name}: {span_us} µs holds no simulated or no measured {edge} samples")
    s_sel = _with_neighbours(st, *span_us)
    ax.axvline(0, color=INK_2, lw=0.6, ls=(0, (2, 2)), zorder=1)
    ax.plot(mt[m_sel] * k, mv[m_sel], color=MEASURED_COLOR, lw=0.9, label=spec.measured_label, zorder=2)
    ax.set_xlim(span_us[0] * k, span_us[1] * k)
    ax.set_xlabel(f"{X_LABELS[spec.kind]} ({unit})")
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
    if spec.sim_axis == "shared":
        ax.plot(st[s_sel] * k, sv[s_sel], color=SIM_COLOR, label=spec.sim_label, zorder=3)
        ax.set_ylabel(f"{QUANTITY_TEX[spec.measured_signal]} ({y_unit})")
        return
    d = _edge_offset(spec, sim, run, edge)
    _own_axis(
        ax,
        spec,
        d,
        measured=(mt[m_sel] * k, mv[m_sel]),
        sim_line=(st[s_sel] * k, sv[s_sel]),
        sim_shown=(st[s_in] * k, sv[s_in]),
        xspan=(span_us[0] * k, span_us[1] * k),
    )


def _edge_offset(spec: FigureSpec, sim: SimCurve, run: MeasuredRun, edge: str) -> float:
    """d for an own-axis edge (V): the sim's VOUT just before the edge minus the measured mean before
    it, both over the edge's main window, so every panel of the edge uses the same d."""
    window = spec.spans(edge)[0]
    st, sv = sim_edge(spec, sim, edge)
    mt, mv = capture_for(spec, run, edge, window)
    before = (mt >= window[0] * 1e-6) & (mt < 0)
    return float(sv[st <= 0][-1] - (np.mean(mv[before]) if before.any() else mv[0]))


_PENDING_LABELS: list[Callable[[], None]] = []
"""Offset labels _own_axis has drawn but not yet placed; make_figure places them at the end."""


def _own_axis(ax, spec: FigureSpec, d: float, *, measured, sim_line, sim_shown, xspan) -> None:
    """The sim on a right-hand axis with the same span as the left (same V/div), offset by d (V).

    measured: (x, y) already on ax. sim_line: (x, y) to draw, neighbours included. sim_shown: the
    sim's (x, y) inside the panel, which with the measured points sets the limits. xspan: the
    panel's x limits. d is printed in whichever corner the curves leave emptiest.
    """
    (mx, my), (_, sy) = measured, sim_shown
    shifted = sy - d  # the sim in the left axis's terms, where it is drawn
    lo, hi = min(my.min(), shifted.min()), max(my.max(), shifted.max())
    span = hi - lo or 1e-3
    # The sim's line, not just its samples (Spectre writes few where it is flat), and the measured
    # points: where the label must not go.
    lx, ly = sim_line
    dense_x = np.linspace(max(lx.min(), xspan[0]), min(lx.max(), xspan[1]), 400)
    dense_y = np.interp(dense_x, lx, ly) - d
    xs, ys = np.r_[mx, dense_x], np.r_[my, dense_y]
    corners = [
        (0.98, 0.04, "right", "bottom"),
        (0.02, 0.96, "left", "top"),
        (0.98, 0.96, "right", "top"),
        (0.02, 0.04, "left", "bottom"),
    ]
    twin = ax.twinx()
    twin.plot(*sim_line, color=SIM_COLOR, label=_sim_line_label(spec), zorder=3)
    twin.grid(False)
    twin.spines["right"].set_visible(True)
    twin.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
    q = QUANTITY_TEX[spec.measured_signal]
    ax.set_ylabel(f"{q}, measured (V)", color=MEASURED_COLOR)
    twin.set_ylabel(f"{q}, simulation (V)", color=SIM_COLOR)
    ax.tick_params(axis="y", labelcolor=MEASURED_COLOR)
    twin.tick_params(axis="y", labelcolor=SIM_COLOR)
    label = ax.text(
        0,
        0,
        f"right axis {'+' if d >= 0 else chr(0x2212)}{abs(d) * 1e3:.1f} mV",
        transform=ax.transAxes,
        fontsize=7.5,
        color=INK_2,
    )
    _PENDING_LABELS.append(lambda: _place_offset_label(ax, twin, label, d, corners, xs, ys, xspan, lo, span))


def _place_offset_label(ax, twin, label, d: float, corners, xs, ys, xspan, lo: float, span: float) -> None:
    """Put an own-axis panel's offset label in the emptiest corner and set both y limits (V).

    Runs once the whole figure is built: the label's size as a fraction of the panel is only
    known after the layout has made room for every panel's right-hand axis.
    """
    ax.figure.draw_without_rendering()
    box = label.get_window_extent()
    w = min(1.1 * box.width / ax.bbox.width, 0.96)
    h = min(1.3 * box.height / ax.bbox.height, 0.5)

    def crowd(c, bottom: float, top: float) -> int:
        fx = (xs - xspan[0]) / (xspan[1] - xspan[0])
        fy = (ys - (lo - bottom)) / (span + bottom + top)
        x0 = c[0] - w if c[2] == "right" else c[0]
        y0 = c[1] if c[3] == "bottom" else c[1] - h
        return int(np.sum((fx >= x0) & (fx <= x0 + w) & (fy >= y0) & (fy <= y0 + h)))

    # 8 % padding; if every corner holds data, more room above it (on both axes alike, so the V/div
    # stays equal) until the top corners are clear.
    hi = lo + span
    bottom = 0.08 * span
    for top in (0.08 * span, 0.3 * span, 0.6 * span):
        x, y, ha, va = min(corners, key=lambda c: crowd(c, bottom, top))
        if crowd((x, y, ha, va), bottom, top) == 0:
            break
    ax.set_ylim(lo - bottom, hi + top)
    twin.set_ylim(lo - bottom + d, hi + top + d)  # the same span: the same V/div on both sides
    label.set_position((x, y))
    label.set_horizontalalignment(ha)
    label.set_verticalalignment(va)


def _legend(fig, spec: FigureSpec) -> None:
    """One legend under the figure: simulation, then measured (as on the DC figures)."""
    want = [_sim_line_label(spec), spec.measured_label]
    found: dict[str, object] = {}
    for ax in fig.axes:
        for line in ax.get_lines():
            found.setdefault(line.get_label(), line)
    fig.legend([found[w] for w in want], want, loc="outside lower center", ncols=2)


def _transient_figure(spec: FigureSpec, sim: SimCurve, run: MeasuredRun):
    """With a zoom: one row per edge, its window then its zoom. x labels only on the bottom row
    when every row has the same spans; otherwise on each panel, since the units can differ by row.
    Without a zoom: the two edges side by side, the size of a DC figure."""
    ncols = len(spec.spans(EDGES[0]))
    if ncols == 1:
        fig, row = plt.subplots(1, len(EDGES), figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
        for i, (ax, edge) in enumerate(zip(row, EDGES, strict=True)):
            _draw_edge(ax, spec, sim, run, edge, spec.spans(edge)[0])
            ax.set_title(f"({'ab'[i]}) {_edge_title(spec.kind, run, edge)}", fontweight="normal")
        _legend(fig, spec)
        return fig, list(row)
    fig, axes = plt.subplots(
        len(EDGES),
        ncols,
        figsize=(WIDTH_IN, ROW_HEIGHT_IN * len(EDGES)),
        layout="constrained",
        squeeze=False,
    )
    letters = iter("abcdefgh")
    for row, edge in zip(axes, EDGES, strict=True):
        for col, (ax, span) in enumerate(zip(row, spec.spans(edge), strict=True)):
            _draw_edge(ax, spec, sim, run, edge, span)
            unit, k = _time_unit(span)
            what = (
                _edge_title(spec.kind, run, edge)
                if col == 0
                else f"zoom, {_num(span[0] * k)} to {_num(span[1] * k)} {unit}"
            )
            ax.set_title(f"({next(letters)}) {what}", fontweight="normal")
    if all(spec.spans(e) == spec.spans(EDGES[0]) for e in EDGES):
        for ax in axes[:-1].flat:
            ax.set_xlabel("")
    _legend(fig, spec)
    return fig, axes[0]


def _draw_psrr(ax, spec: FigureSpec, sim: SimCurve | None, run: MeasuredRun) -> None:
    """PSRR (dB) against frequency (Hz) on a log axis: the sim as a line, the measured points as
    markers. A point the bench flagged floor_limited (VOUT ripple at the meter's floor) is only a
    lower bound, so it is drawn hollow and named in the legend."""
    if sim is not None:  # None until the sim is exported: the measurement alone
        ax.semilogx(sim.x, sim.y, color=SIM_COLOR, label=spec.sim_label, zorder=2)
    fl = run.floor_limited if len(run.floor_limited) else np.zeros(len(run.x), dtype=bool)
    # one line through every measured point, the floor-limited ones too, under the markers
    ax.semilogx(run.x, run.vout, "-", color=MEASURED_COLOR, lw=JOIN_LW, zorder=2.5, label="_measured_join")
    marker = {"ms": 3.2, "mew": 0.5, "zorder": 3}
    ax.semilogx(
        run.x[~fl],
        run.vout[~fl],
        "o",
        color=MEASURED_COLOR,
        mec=MEASURED_COLOR,
        label=spec.measured_label,
        **marker,
    )
    if fl.any():
        ax.semilogx(
            run.x[fl],
            run.vout[fl],
            "o",
            mfc="white",
            mec=MEASURED_COLOR,
            mew=0.9,
            ms=3.2,
            zorder=3,
            label=f"{spec.measured_label}, at the meter floor (a lower bound)",
        )
    ax.set_xlabel(X_LABELS[spec.kind])
    ax.set_ylabel(PSRR_LABEL)
    ax.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
    ax.grid(True, which="major")
    # the measured entry as drawn, marker and joining line together (they are two artists)
    handles, labels = ax.get_legend_handles_labels()
    i = labels.index(spec.measured_label)
    handles[i] = Line2D([], [], marker="o", ls="-", lw=JOIN_LW, ms=3.2, color=MEASURED_COLOR)
    # under the figure, as on the transient, temperature and iq figures: clear of the data
    ax.figure.legend(handles, labels, loc="outside lower center", ncols=len(labels))


def _draw(ax, spec: FigureSpec, sim: SimCurve, run: MeasuredRun, xlim: tuple[float, float] | None) -> None:
    if spec.kind == "psrr":
        _draw_psrr(ax, spec, sim, run)
        return
    scale = 1e3 if spec.kind == "load-reg" else 1.0  # A -> mA on the axis
    sx, sy, mx, my = sim.x * scale, sim.y, run.x * scale, run.vout
    if xlim is not None:
        sel_s = (sx >= xlim[0] - 1e-9) & (sx <= xlim[1] + 1e-9)
        sel_m = (mx >= xlim[0] - 1e-9) & (mx <= xlim[1] + 1e-9)
        if not sel_s.any() or not sel_m.any():
            raise ReportInputError(f"{spec.name}: zoom_x {xlim} holds no simulated or no measured points")
        sx, sy, mx, my = sx[sel_s], sy[sel_s], mx[sel_m], my[sel_m]
    if spec.sim_axis != "own":  # drawn first, so the legend reads simulation, then measured
        ax.plot(sx, sy, color=SIM_COLOR, label=spec.sim_label, zorder=2)
    ax.plot(
        mx,
        my,
        "o-" if spec.kind in JOINED_KINDS else "o",
        ms=3.2,
        lw=JOIN_LW,
        color=MEASURED_COLOR,
        mec=MEASURED_COLOR,
        label=spec.measured_label,
        zorder=3,
    )
    ax.set_xlabel(X_LABELS[spec.kind])
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
    if xlim is not None:
        ax.set_xlim(*xlim)
    d = 0.0
    if spec.sim_axis == "own":
        # d: the mean of sim minus measured at the measured points the sim covers (sim interpolated
        # there, as Spectre's own output is), so the two curves sit on each other on average.
        overlap = (mx >= sx.min()) & (mx <= sx.max())
        if not overlap.any():
            raise ReportInputError(
                f"{spec.name}: no measured point inside the sim's range: no offset to align"
            )
        d = float(np.mean(np.interp(mx[overlap], sx, sy) - my[overlap]))
        if spec.kind == "line-reg":
            _mark_dropout(ax, sim, run, xlim, d)
        if xlim is None:  # both curves, with matplotlib's usual 5 % margins, set before the label goes in
            x0, x1 = min(sx.min(), mx.min()), max(sx.max(), mx.max())
            margin = 0.05 * (x1 - x0)
            ax.set_xlim(x0 - margin, x1 + margin)
        xspan = ax.get_xlim()
        _own_axis(ax, spec, d, measured=(mx, my), sim_line=(sx, sy), sim_shown=(sx, sy), xspan=xspan)
        return
    if spec.kind == "line-reg":
        _mark_dropout(ax, sim, run, xlim, d)
    ax.set_ylabel(f"{QUANTITY_TEX[spec.measured_signal]} (V)")
    if spec.kind != "temp-curve":  # temp-curve: the curves cross the whole panel; legend under it
        ax.legend(loc="best")


def _mark_dropout(ax, sim: SimCurve, run: MeasuredRun, xlim: tuple[float, float] | None, d: float) -> None:
    """Mark each curve's dropout point (dropout_point(), the summary's rule) with a dotted line down
    from it and its value in mV, if the point is inside the panel. d: V the sim is drawn shifted down
    by on its own axis (0 on a shared one), so its mark sits on its line. Nothing for a sweep that
    doesn't include 1.8 V or never reaches the point; the summary table reports those as bounds."""
    # Labels below and right of each point: on a line-reg sweep the curves only rise from the knee
    # to the right, so that corner is empty; the two are stacked so they don't meet.
    for tag, x, y, color, dy in (
        ("sim", sim.x, sim.y, SIM_COLOR, -8),
        ("measured", run.x, run.vout, MEASURED_COLOR, -20),
    ):
        try:
            point = dropout_point(x, y)
        except ReportInputError:
            return
        if point is None:
            continue
        vin_d, vout_d = point
        if xlim is not None and not xlim[0] <= vin_d <= xlim[1]:
            continue
        shown = vout_d - d if tag == "sim" else vout_d
        ax.axvline(vin_d, color=color, lw=0.8, ls=(0, (1, 2)), zorder=1, label=f"_dropout {tag} line")
        ax.plot(
            [vin_d],
            [shown],
            "D",
            ms=4.5,
            color=color,
            mec="white",
            mew=0.6,
            zorder=4,
            label=f"_dropout {tag}",
        )
        ax.annotate(
            f"dropout {(vin_d - vout_d) * 1e3:.0f} mV",
            (vin_d, shown),
            xytext=(8, dy),
            textcoords="offset points",
            ha="left",
            va="top",
            fontsize=7.5,
            color=color,
            bbox={"fc": "white", "ec": "none", "pad": 0.5, "alpha": 0.85},
            zorder=5,
        )


def _keep_inside(fig) -> None:
    """Move any annotation that sticks out of its panel (into a right-hand axis's ticks, say) back
    inside it, by the overflow. Runs last, once every panel has its final size."""
    fig.draw_without_rendering()
    pad = 2.0  # px
    for ax in fig.axes:
        for text in ax.texts:
            if not isinstance(text, Annotation):
                continue
            box, panel = text.get_window_extent(), ax.bbox
            dx = min(panel.x1 - pad - box.x1, 0.0) or max(panel.x0 + pad - box.x0, 0.0)
            if dx:
                x, y = text.xyann
                text.xyann = (x + dx * 72.0 / fig.dpi, y)  # px -> points


SINE_LOOP_HALF_V = 0.08  # enable-sine panel (b): at least this far (V) either side of the thresholds
IN_STYLE = {"ls": (0, (4, 2)), "lw": 0.8}  # enable-sine: EN_AIN dashed, EN_OUT solid


def _sine_figure(spec: FigureSpec, sim: SimCurve, run: MeasuredRun):
    """enable-sine: (a) EN_AIN and EN_OUT over one input cycle, each side's t = 0 at its first rising
    switch; (b) EN_OUT against EN_AIN around the thresholds, each side's VT+ / VT- marked."""
    f = float(run.summary["frequency"])
    period = 1 / f
    th_sim = sim_thresholds(sim, f, spec.sim.name)
    th_meas = sine_thresholds(run.x, run.ain, run.vout, f, run.folder.name)
    fig, (ax_t, ax_v) = plt.subplots(1, 2, figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
    span = (-0.25 * period, 1.0 * period)  # s around each side's first rising switch
    for t, ain, out, th, color, label in (
        (sim.x, sim.ain, sim.y, th_sim, SIM_COLOR, spec.sim_label),
        (run.x, run.ain, run.vout, th_meas, MEASURED_COLOR, spec.measured_label),
    ):
        tt = t - th.t_first_rise
        sel = _with_neighbours(tt, *span)
        ax_t.plot(tt[sel] * 1e3, ain[sel], color=color, label=f"_{label} EN_AIN", zorder=2, **IN_STYLE)
        ax_t.plot(tt[sel] * 1e3, out[sel], color=color, lw=1.0, label=f"_{label} EN_OUT", zorder=3)
        ax_v.plot(ain, out, color=color, lw=0.9, label=label, zorder=2 if color == SIM_COLOR else 3)
    ax_t.set_xlim(span[0] * 1e3, span[1] * 1e3)
    ax_t.set_xlabel("Time from the first rising switch (ms)")
    ax_t.set_ylabel("EN_AIN, EN_OUT (V)")
    ax_t.set_title("(a) One input cycle", fontweight="normal")
    vts = [th_sim.vt_rise, th_sim.vt_fall, th_meas.vt_rise, th_meas.vt_fall]
    lo, hi = min(vts) - SINE_LOOP_HALF_V, max(vts) + SINE_LOOP_HALF_V
    ax_v.set_xlim(lo, hi)
    for th, color, y in ((th_sim, SIM_COLOR, 0.62), (th_meas, MEASURED_COLOR, 0.38)):
        for v in (th.vt_rise, th.vt_fall):
            ax_v.axvline(v, color=color, lw=0.7, ls=(0, (1, 2)), zorder=1, label="_threshold")
        ax_v.text(
            0.03,
            y,
            f"VT+ {th.vt_rise * 1e3:.1f} mV\nVT\u2212 {th.vt_fall * 1e3:.1f} mV",
            transform=ax_v.transAxes,
            fontsize=7.5,
            color=color,
            va="center",
        )
    ax_v.set_xlabel(X_LABELS["enable-sine"])
    ax_v.set_ylabel("EN_OUT (V)")
    ax_v.set_title("(b) Transfer curve, at the thresholds", fontweight="normal")
    for ax in (ax_t, ax_v):
        for axis in (ax.xaxis, ax.yaxis):
            axis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
    proxies = [
        plt.Line2D([], [], color=SIM_COLOR, lw=1.0),
        plt.Line2D([], [], color=MEASURED_COLOR, lw=1.0),
        plt.Line2D([], [], color=INK_2, lw=1.0),
        plt.Line2D([], [], color=INK_2, **IN_STYLE),
    ]
    names = [spec.sim_label, spec.measured_label, "EN_OUT", "EN_AIN"]
    fig.legend(proxies, names, loc="outside lower center", ncols=4)
    return fig, [ax_t, ax_v]


def make_figure(spec: FigureSpec, sim: SimCurve | None, run: MeasuredRun):
    """The figure for one pair. DC: with zoom_x, the whole sweep (a) next to the zoom (b).
    Transients: one row per edge, its window_us and (with zoom_us) the zoom next to it.
    enable-sine: one input cycle (a) next to the transfer curve (b)."""
    _PENDING_LABELS.clear()
    with plt.rc_context(STYLE):
        if spec.kind in TRANSIENT_KINDS:
            fig, axes = _transient_figure(spec, sim, run)
        elif spec.kind == "enable-sine":
            fig, axes = _sine_figure(spec, sim, run)
        elif spec.zoom_x is None:
            fig, ax = plt.subplots(figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
            _draw(ax, spec, sim, run, None)
            axes = [ax]
        else:
            fig, axes = plt.subplots(1, 2, figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
            _draw(axes[0], spec, sim, run, None)
            _draw(axes[1], spec, sim, run, spec.zoom_x)
            axes[0].axvspan(*spec.zoom_x, color=GRID, alpha=0.5, lw=0, zorder=0)
            for ax, title in zip(axes, ZOOM_TITLES[spec.kind], strict=True):
                ax.set_title(title, fontweight="normal")
            if axes[1].get_legend() is not None:
                axes[1].get_legend().remove()  # one legend is enough
        if spec.vout_range is not None:
            lo, hi = spec.vout_range
            shown = [v for v in (sim.y, run.vout) if len(v)]
            if min(a.min() for a in shown) < lo or max(a.max() for a in shown) > hi:
                plt.close(fig)
                raise ReportInputError(f"{spec.name}: vout_range {spec.vout_range} would cut off data")
            axes[0].set_ylim(lo, hi)
        if spec.kind == "temp-curve" or (spec.sim_axis == "own" and spec.kind not in TRANSIENT_KINDS):
            _legend(fig, spec)
        cond = _conditions(spec.kind, run)
        heading = "  ·  ".join(t for t in (spec.title, cond) if t)
        if heading:
            fig.suptitle(heading, x=0.01, ha="left", fontsize=10, fontweight="bold", color=INK)
        while _PENDING_LABELS:  # own-axis offset labels, now that every panel has its final size
            _PENDING_LABELS.pop(0)()
        _keep_inside(fig)
    return fig


def save(fig, spec: FigureSpec, out_dir: Path) -> list[Path]:
    """<name>.pdf and <name>.png in out_dir. The PDF records its sources and no creation date,
    so regenerating unchanged data gives an identical file (no spurious git diffs)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    sims = ", ".join(p.name for p in (spec.sim, spec.sim_disabled) if p is not None) or "none"
    runs = ", ".join(p.name for p in [spec.measured, *spec.measured_rails])
    source = f"sim: {sims}; measured: {runs}"
    pdf, png = out_dir / f"{spec.name}.pdf", out_dir / f"{spec.name}.png"
    with plt.rc_context(STYLE):
        fig.savefig(pdf, metadata={"Title": spec.title or spec.name, "Subject": source, "CreationDate": None})
        fig.savefig(png, dpi=DPI, metadata={"Description": source})
    plt.close(fig)
    return [pdf, png]


# --- Iq: quiescent and shutdown current ---------------------------------------------------------
# Each rail's name on the figure and in the table. "en" (EN_VDD) isn't here: that option was removed
# from ldo-bench (its ~0.3 nA is under the DMM's count) and enable-current measures it.
IQ_RAILS = {"total": "Total input", "bgr": "BGR_VDD", "ota": "OTA_VDD", "vdd": "VDD"}
# One colour per run: the total in the measured colour, each rail in another Stanford colour
# (Poppy, Plum, Brown). The simulation keeps SIM_COLOR.
IQ_COLORS = {"total": MEASURED_COLOR, "bgr": "#e98300", "ota": "#620059", "vdd": "#5d4b3c"}
IQ_STATES = ("enabled", "disabled")
IQ_TITLES = {"enabled": "(a) Enabled (quiescent)", "disabled": "(b) Disabled (shutdown)"}
IQ_VIN_V = 1.8  # the summary table's currents are at this VIN (V)
UA = 1e6  # A -> µA


@dataclass(frozen=True)
class IqState:
    """One state's sweep of an iq run: VIN (V), the current (A) and whether each reading was under
    the DMM's floor (then it is only an upper bound), sorted by VIN."""

    vin: np.ndarray
    current: np.ndarray
    below_floor: np.ndarray


@dataclass(frozen=True)
class IqRun:
    """A valid, measured iq run: which rail it measured, the DMM floor (A) and each state's sweep."""

    folder: Path
    rail: str
    floor_a: float
    states: dict[str, IqState]


@dataclass(frozen=True)
class IqData:
    """An iq figure's inputs: the total-input run, the single-rail runs, and the sims if given
    (supply current in A against VIN in V, LDO enabled / disabled)."""

    total: IqRun
    rails: list[IqRun]
    sim_enabled: SimCurve | None = None
    sim_disabled: SimCurve | None = None

    def runs(self) -> list[IqRun]:
        return [self.total, *self.rails]


def read_iq_run(folder: Path) -> IqRun:
    """Load a saved iq run (data.csv: state, vin_v, current_a, below_floor). Refuses what read_run
    refuses, EN_VDD runs, and runs without both an enabled and a disabled sweep."""
    _, summary = _checked_run(folder, "iq")
    rail, floor = summary.get("rail"), summary.get("floor_a")
    if rail not in IQ_RAILS:
        raise ReportInputError(
            f"{folder.name}: rail {rail!r}; the figure takes {', '.join(IQ_RAILS)} (EN_VDD is enable-current's)"
            if rail == "en"
            else f"{folder.name}: rail {rail!r} isn't one of {', '.join(IQ_RAILS)}"
        )
    if not isinstance(floor, int | float) or not math.isfinite(floor) or floor <= 0:
        raise ReportInputError(f"{folder.name}/summary.json: needs floor_a, the DMM floor in A")
    try:
        with (folder / "data.csv").open(newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
    except FileNotFoundError as e:
        raise ReportInputError(f"missing data.csv in {folder}") from e
    states = {}
    for state in IQ_STATES:
        mine = [r for r in rows if r.get("state") == state]
        try:
            vin = np.array([float(r["vin_v"]) for r in mine])
            cur = np.array([float(r["current_a"]) for r in mine])
            flags = [r["below_floor"].strip() for r in mine]
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise ReportInputError(
                f"{folder.name}/data.csv: needs numeric vin_v and current_a, and below_floor ({e})"
            ) from e
        if any(f not in ("True", "False") for f in flags):
            raise ReportInputError(f"{folder.name}/data.csv: below_floor must be True or False on every row")
        if len(vin) < 2 or not (np.all(np.isfinite(vin)) and np.all(np.isfinite(cur))):
            raise ReportInputError(f"{folder.name}/data.csv: needs at least two finite {state} points")
        order = np.argsort(vin, kind="stable")
        states[state] = IqState(vin[order], cur[order], np.array([f == "True" for f in flags])[order])
    return IqRun(folder, rail, float(floor), states)


def _read_iq_sim(path: Path | None, signal: str) -> SimCurve | None:
    if path is None:
        return None
    sim = read_sim_csv(path, signal)
    if sim.x.min() < 0 or sim.x.max() > 10:
        raise ReportInputError(f"{path.name}: X should be VIN in V, got {sim.x.min():g} to {sim.x.max():g}")
    if np.max(np.abs(sim.y)) > 0.1:
        raise ReportInputError(
            f"{path.name}: Y should be the supply current in A, goes to {np.max(np.abs(sim.y)):g}"
        )
    return sim


def read_iq_for(spec: FigureSpec) -> IqData:
    """The iq figure's runs and sims, checked: `measured` is the total input current, each of
    `measured_rails` one rail, no rail twice."""
    total = read_iq_run(spec.measured)
    if total.rail != "total":
        raise ReportInputError(
            f"{spec.measured.name}: measured must be the total input current (rail 'total'), "
            f"it is {total.rail!r}; put single rails in measured_rails"
        )
    rails = [read_iq_run(p) for p in spec.measured_rails]
    for r in rails:
        if r.rail == "total":
            raise ReportInputError(f"{r.folder.name}: measured_rails takes runs of one rail, not the total")
    names = [r.rail for r in rails]
    if len(set(names)) != len(names):
        raise ReportInputError(f"{spec.name}: measured_rails has a rail twice ({', '.join(names)})")
    return IqData(
        total,
        rails,
        _read_iq_sim(spec.sim, spec.sim_signal),
        _read_iq_sim(spec.sim_disabled, spec.sim_signal),
    )


def make_iq_figure(spec: FigureSpec, data: IqData):
    """Two panels against VIN, in µA: (a) enabled, (b) disabled. Every run as measured (the total,
    then each rail); a reading under the DMM floor is drawn hollow at the floor (an upper bound),
    never as a number. The sims, when given, on their panel."""
    with plt.rc_context(STYLE):
        fig, axes = plt.subplots(1, 2, figsize=(WIDTH_IN, HEIGHT_IN), layout="constrained")
        handles: dict[str, object] = {}
        for ax, state in zip(axes, IQ_STATES, strict=True):
            sim = data.sim_enabled if state == "enabled" else data.sim_disabled
            if sim is not None:
                (h,) = ax.plot(sim.x, sim.y * UA, color=SIM_COLOR, label=spec.sim_label, zorder=2)
                handles.setdefault(spec.sim_label, h)
            for run in data.runs():
                st, label, color = run.states[state], IQ_RAILS[run.rail], IQ_COLORS[run.rail]
                ok = ~st.below_floor
                if ok.any():
                    (h,) = ax.plot(
                        st.vin[ok],
                        st.current[ok] * UA,
                        "o-",
                        color=color,
                        ms=3.2,
                        lw=1.2,
                        label=label,
                        zorder=3,
                    )
                    handles.setdefault(label, h)
                if st.below_floor.any():
                    n = int(st.below_floor.sum())
                    (h,) = ax.plot(
                        st.vin[st.below_floor],
                        [run.floor_a * UA] * n,
                        "v",
                        mfc="white",
                        mec=color,
                        mew=0.9,
                        ms=4,
                        ls="none",
                        label=f"{label}, under the DMM floor",
                        zorder=3,
                    )
                    handles.setdefault(label, h)
            ax.set_xlabel(X_LABELS["iq"])
            ax.set_ylabel(r"Supply current (µA)")
            ax.set_ylim(bottom=0)
            ax.yaxis.set_major_locator(MaxNLocator(nbins=6, steps=TICK_STEPS))
            ax.set_title(IQ_TITLES[state], fontweight="normal")
        proxies = list(handles.values())
        names = list(handles)
        if any(r.states[s].below_floor.any() for r in data.runs() for s in IQ_STATES):
            proxies.append(axes[0].plot([], [], "v", mfc="white", mec=INK_2, mew=0.9, ms=4, ls="none")[0])
            names.append("under the DMM floor (an upper bound)")
        fig.legend(proxies, names, loc="outside lower center", ncols=min(len(names), 4))
        heading = "  ·  ".join(t for t in (spec.title, spec.measured_label, "no load") if t)
        fig.suptitle(heading, x=0.01, ha="left", fontsize=10, fontweight="bold", color=INK)
        _keep_inside(fig)
    return fig


def current_at(st: IqState, floor_a: float, vin: float) -> Value:
    """The current (µA) at vin, linear between the two sweep points around it; None outside the
    sweep. If either of those points is under the DMM floor, an upper bound ("<"): the
    interpolation with those points at the floor."""
    if not st.vin.min() <= vin <= st.vin.max():
        return Value(None)
    i = int(np.searchsorted(st.vin, vin))
    near = slice(i, i + 1) if st.vin[min(i, len(st.vin) - 1)] == vin else slice(max(i - 1, 0), i + 1)
    if st.below_floor[near].any():
        capped = np.where(st.below_floor, floor_a, st.current)
        return Value(float(np.interp(vin, st.vin, capped)) * UA, "<")
    return Value(float(np.interp(vin, st.vin, st.current)) * UA)


def _sim_current_at(sim: SimCurve | None, vin: float) -> Value:
    if sim is None or not sim.x.min() <= vin <= sim.x.max():
        return Value(None)
    return Value(float(np.interp(vin, sim.x, sim.y)) * UA)


def iq_metrics(data: IqData) -> list[Metric]:
    """Quiescent (enabled) and shutdown (disabled) current at IQ_VIN_V, for every run: the total
    first, then each rail. The sim column is the total's sims; n/a for the rails."""
    rows = []
    for state, what, fmt in (("enabled", "Quiescent", "{:.1f}"), ("disabled", "Shutdown", "{:.2f}")):
        sim = data.sim_enabled if state == "enabled" else data.sim_disabled
        for run in data.runs():
            name = "total input" if run.rail == "total" else IQ_RAILS[run.rail]
            rows.append(
                Metric(
                    f"{what} current, {name} @ VIN {IQ_VIN_V:g} V",
                    "µA",
                    fmt,
                    _sim_current_at(sim, IQ_VIN_V) if run.rail == "total" else Value(None),
                    current_at(run.states[state], run.floor_a, IQ_VIN_V),
                )
            )
    return rows


# --- Summary table ------------------------------------------------------------------------------
@dataclass(frozen=True)
class Value:
    """One number of the summary table, in the row's unit. bound: "" for a value, ">=" when the
    measurement is only a lower bound (PSRR at the meter's floor), ">" / "<" when the event isn't
    in the data and the number is the limit the data does give; number None: not available."""

    number: float | None
    bound: Literal["", ">=", ">", "<"] = ""

    def text(self, fmt: str) -> str:
        if self.number is None:
            return "n/a"
        sign = {"": "", ">=": "≥ ", ">": "> ", "<": "< "}[self.bound]
        return sign + fmt.format(self.number).replace("-", "\u2212")


@dataclass(frozen=True)
class Metric:
    """A summary row: what, unit, number format, then the sim's and the measured value."""

    label: str
    unit: str
    fmt: str
    sim: Value
    measured: Value


def crossing(t: np.ndarray, y: np.ndarray, level: float, rising: bool) -> float | None:
    """The first t where y reaches level (from below when rising, from above when falling), linearly
    interpolated between the two samples around it; t[0] if y is already there; None if never."""
    hit = (y >= level) if rising else (y <= level)
    if not hit.any():
        return None
    i = int(np.argmax(hit))
    if i == 0:
        return float(t[0])
    return float(t[i - 1] + (level - y[i - 1]) * (t[i] - t[i - 1]) / (y[i] - y[i - 1]))


def _edge_time(t: np.ndarray, y: np.ndarray, level: float, rising: bool) -> Value:
    """Time (ms) from t = 0 to y crossing level, or a "> end of data" bound if it never does."""
    after = t >= 0
    hit = crossing(t[after], y[after], level, rising)
    return Value(hit * 1e3) if hit is not None else Value(float(t[-1]) * 1e3, ">")


def enable_metrics(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> list[Metric]:
    """Start-up (EN edge to VOUT at 99 % of its enabled level) and shutdown (EN edge to VOUT at 10 %)
    times in ms, and the enabled VOUT, by the same rule on both sides. t = 0 is sim_edges in the sim
    and the bench's EN trigger in the run. The enabled level: the sim's VOUT just before its EN-off
    edge, the measured mean before the EN-off trigger (longest capture)."""
    assert spec.sim_edges is not None
    t_on, t_off = spec.sim_edges
    v_on_sim = float(sim.y[sim.x <= t_off][-1])
    rt, rv = run.edges["rising"][-1]
    ft, fv = run.edges["falling"][-1]
    if not np.any(ft < 0):
        raise ReportInputError(f"{spec.name}: the measured EN-off capture has no samples before the edge")
    v_on_meas = float(np.mean(fv[ft < 0]))
    return [
        Metric(
            "Start-up delay (EN to 10 % VOUT)",
            "ms",
            "{:.2f}",
            _edge_time(sim.x - t_on, sim.y, 0.10 * v_on_sim, rising=True),
            _edge_time(rt, rv, 0.10 * v_on_meas, rising=True),
        ),
        Metric(
            "Start-up time (EN to 99 % VOUT)",
            "ms",
            "{:.2f}",
            _edge_time(sim.x - t_on, sim.y, 0.99 * v_on_sim, rising=True),
            _edge_time(rt, rv, 0.99 * v_on_meas, rising=True),
        ),
        Metric(
            "Shutdown time (EN to 10 % VOUT)",
            "ms",
            "{:.2f}",
            _edge_time(sim.x - t_off, sim.y, 0.10 * v_on_sim, rising=False),
            _edge_time(ft, fv, 0.10 * v_on_meas, rising=False),
        ),
        Metric("VOUT, enabled", "V", "{:.3f}", Value(v_on_sim), Value(v_on_meas)),
    ]


def enable_sine_metrics(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> list[Metric]:
    """VT+, VT- and hysteresis (mV), and EN_OUT chatter (extra crossings per switch), by
    sine_thresholds() on both sides (the sim from its second input cycle). The bench samples at
    its sample_rate, so chatter faster than that can't show in the measured column."""
    f = float(run.summary["frequency"])
    a = sim_thresholds(sim, f, spec.sim.name)
    b = sine_thresholds(run.x, run.ain, run.vout, f, run.folder.name)
    fs = run.summary.get("sample_rate")
    at = f", bench at {fs / 1e6:.2g} MS/s" if isinstance(fs, int | float) else ""
    return [
        Metric("Threshold rising, VT+", "mV", "{:.1f}", Value(a.vt_rise * 1e3), Value(b.vt_rise * 1e3)),
        Metric("Threshold falling, VT\u2212", "mV", "{:.1f}", Value(a.vt_fall * 1e3), Value(b.vt_fall * 1e3)),
        Metric(
            "Hysteresis (VT+ \u2212 VT\u2212)",
            "mV",
            "{:.1f}",
            Value(a.hysteresis * 1e3),
            Value(b.hysteresis * 1e3),
        ),
        Metric(
            f"Output chatter (extra EN_OUT edges per switch{at})",
            "",
            "{:.1f}",
            Value(a.chatter),
            Value(b.chatter),
        ),
    ]


DROPOUT_VIN_V = 1.8  # VOUT at this VIN is the regulated level the dropout is measured from


DROPOUT_FRACTION = 0.99  # VOUT this fraction of its 1.8 V value marks the dropout point


def _dropout_search(vin: np.ndarray, vout: np.ndarray) -> tuple[float, float | None, float]:
    """(target VOUT, the dropout VIN or None if the sweep never gets there, the sweep's lowest VIN)."""
    if not vin.min() <= DROPOUT_VIN_V <= vin.max():
        raise ReportInputError(f"dropout: the sweep ({vin.min():g} to {vin.max():g} V) doesn't include 1.8 V")
    target = DROPOUT_FRACTION * float(np.interp(DROPOUT_VIN_V, vin, vout))
    below = vin <= DROPOUT_VIN_V
    x, y = vin[below][::-1], vout[below][::-1]  # from 1.8 V down
    vd = crossing(-x, y, target, rising=False)  # -x increases as VIN goes down
    return target, (None if vd is None else -vd), float(x[-1])


def dropout_point(vin: np.ndarray, vout: np.ndarray) -> tuple[float, float] | None:
    """(VIN, VOUT) in V at the dropout point dropout() measures, or None if the sweep never reaches it."""
    target, vin_d, _ = _dropout_search(vin, vout)
    return None if vin_d is None else (vin_d, target)


def dropout(vin: np.ndarray, vout: np.ndarray) -> Value:
    """Dropout voltage (mV): going down from VIN = 1.8 V, the first VIN where VOUT is 1 % below its
    value at 1.8 V; dropout = that VIN minus VOUT there (interpolated between the two sweep points
    around it). If the sweep never gets there, an upper bound: its lowest VIN minus 99 % VOUT."""
    target, vin_d, lowest = _dropout_search(vin, vout)
    if vin_d is None:
        return Value((lowest - target) * 1e3, "<")
    return Value((vin_d - target) * 1e3)


def line_reg_metrics(sim: SimCurve, run: MeasuredRun) -> list[Metric]:
    """Dropout (mV) of the sim and the measured sweep, at the run's load."""
    load = run.summary.get("i_load_a")
    at = f" @ {load * 1e3:.0f} mA" if isinstance(load, int | float) else ""
    return [
        Metric(
            f"Line regulation{at} ({LINE_REG_FIT_V[0]:g} to {LINE_REG_FIT_V[1]:g} V fit)",
            "mV/V",
            "{:.1f}",
            line_reg_slope(sim.x, sim.y),
            line_reg_slope(run.x, run.vout),
        ),
        Metric(
            f"Dropout{at} (VOUT 1 % low)", "mV", "{:.0f}", dropout(sim.x, sim.y), dropout(run.x, run.vout)
        ),
    ]


LINE_REG_FIT_V = (1.7, 1.9)  # line regulation: the slope of a straight-line fit over this VIN range (V)


def line_reg_slope(vin: np.ndarray, vout: np.ndarray) -> Value:
    """Line regulation (mV/V): the least-squares slope of VOUT against VIN over LINE_REG_FIT_V, the
    points inside it as they are. n/a if the sweep has fewer than two points there."""
    lo, hi = LINE_REG_FIT_V
    sel = (vin >= lo - 1e-9) & (vin <= hi + 1e-9)
    if sel.sum() < 2 or vin[sel].min() > lo + 0.01 or vin[sel].max() < hi - 0.01:
        return Value(None)
    return Value(float(np.polyfit(vin[sel], vout[sel], 1)[0]) * 1e3)


def load_reg_change(i_load: np.ndarray, vout: np.ndarray, span_a: tuple[float, float]) -> tuple[Value, Value]:
    """(VOUT at span_a's high load minus VOUT at its low load in mV, the output resistance -dV/dI in
    Ω), VOUT interpolated between the sweep points around each load. n/a if the sweep doesn't span it."""
    lo, hi = span_a
    if i_load.min() > lo + 1e-9 or i_load.max() < hi - 1e-9:
        return Value(None), Value(None)
    order = np.argsort(i_load)
    v_lo, v_hi = np.interp([lo, hi], i_load[order], vout[order])
    dv = float(v_hi - v_lo)
    return Value(dv * 1e3), Value(-dv / (hi - lo))


def load_reg_metrics(sim: SimCurve, run: MeasuredRun) -> list[Metric]:
    """VOUT change (mV) and output resistance (Ω) by load_reg_change() on both, over the loads both
    sweeps cover (the sim from 1 mA, the bench to just under 20 mA), so neither is extrapolated."""
    span = (max(sim.x.min(), run.x.min()), min(sim.x.max(), run.x.max()))
    if span[1] <= span[0]:
        raise ReportInputError("load regulation: the sim and the measured sweep share no load range")
    (sd, sr), (md, mr) = load_reg_change(sim.x, sim.y, span), load_reg_change(run.x, run.vout, span)
    text = f"{span[0] * 1e3:.1f} → {span[1] * 1e3:.1f} mA"
    return [
        Metric(f"Load regulation, {text} (VOUT change)", "mV", "{:.2f}", sd, md),
        Metric(f"Output resistance, {text}", "Ω", "{:.3f}", sr, mr),
    ]


def step_peak(t: np.ndarray, v: np.ndarray, window_s: tuple[float, float], direction: int) -> Value:
    """The peak of one edge at t = 0 (s), in mV from the level before it: v's extreme over
    (0, window end] in `direction` (-1: the drop, +1: the overshoot) minus the time-mean of v from
    the window's start to the edge (trapezoids, so a sparse sim's samples count for the time they
    span; the window's ends and the edge are interpolated in)."""
    lo, hi = window_s
    if t[0] > lo or t[-1] < hi:
        raise ReportInputError(f"step_peak: the data ({t[0]:g} to {t[-1]:g} s) doesn't cover {window_s} s")
    inner = (t > lo) & (t < hi)
    t, v = np.r_[lo, t[inner], hi], np.r_[np.interp(lo, t, v), v[inner], np.interp(hi, t, v)]
    before, after = t < 0, t >= 0
    if not after.any() or lo >= 0:
        raise ReportInputError("step_peak: the window needs time before and after the edge")
    tb, vb = np.r_[t[before], 0.0], np.r_[v[before], np.interp(0.0, t, v)]  # up to the edge itself
    pre = float(np.sum((vb[1:] + vb[:-1]) / 2 * np.diff(tb)) / (tb[-1] - tb[0]))
    extreme = float(v[after].min() if direction < 0 else v[after].max())
    return Value((extreme - pre) * 1e3)


def transient_metrics(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> list[Metric]:
    """Per edge, the drop or the overshoot (mV, signed) by step_peak() over the edge's main window
    on both sides (the measured capture that covers it). load-tran: the load step up drops VOUT, the
    step down overshoots; line-tran: the VIN step up overshoots, the step down drops."""
    rows = []
    for edge in EDGES:
        window = spec.spans(edge)[0]
        window_s = (window[0] * 1e-6, window[1] * 1e-6)
        up = edge == "rising"
        direction = (-1 if up else 1) if spec.kind == "load-tran" else (1 if up else -1)
        word = "drop" if direction < 0 else "overshoot"
        rows.append(
            Metric(
                f"{_edge_title(spec.kind, run, edge)}: {word}",
                "mV",
                "{:.2f}",
                step_peak(*sim_edge(spec, sim, edge), window_s, direction),
                step_peak(*capture_for(spec, run, edge, window), window_s, direction),
            )
        )
    return rows


def temp_drift(temp: np.ndarray, v: np.ndarray, t_range: tuple[float, float]) -> tuple[Value, Value]:
    """(span in mV, drift in ppm/°C) of v over t_range (°C), endpoints interpolated. Drift by the box
    method: span / (mean v x temperature range)."""
    lo, hi = t_range
    if temp.min() > lo + 1e-9 or temp.max() < hi - 1e-9:
        return Value(None), Value(None)
    order = np.argsort(temp)
    t, y = temp[order], v[order]
    inside = (t > lo) & (t < hi)
    yy = np.r_[np.interp(lo, t, y), y[inside], np.interp(hi, t, y)]
    span = float(yy.max() - yy.min())
    return Value(span * 1e3), Value(span / (float(yy.mean()) * (hi - lo)) * 1e6)


def temp_metrics(spec: FigureSpec, sim: SimCurve, run: MeasuredRun) -> list[Metric]:
    """Span (mV) and drift (ppm/°C) over the measured temperature range, by temp_drift() on both."""
    t_range = (float(run.x.min()), float(run.x.max()))
    (ss, sp), (ms, mp) = temp_drift(sim.x, sim.y, t_range), temp_drift(run.x, run.vout, t_range)
    q = QUANTITY_TEX[spec.measured_signal]
    over = f"{t_range[0]:.0f} to {t_range[1]:.0f} °C"
    return [
        Metric(f"{q} span, {over}", "mV", "{:.2f}", ss, ms),
        Metric(f"{q} drift, {over} (box method)", "ppm/°C", "{:.0f}", sp, mp),
    ]


def psrr_at(freq: np.ndarray, db: np.ndarray, f: float, floor: np.ndarray | None = None) -> Value:
    """PSRR (dB) at f, interpolated linearly in log f between the two points around it; None outside
    the data. A lower bound (">=") if either of those points is at the meter's floor."""
    if not freq.min() <= f <= freq.max():
        return Value(None)
    value = float(np.interp(math.log10(f), np.log10(freq), db))
    if floor is not None and len(floor):
        i = int(np.searchsorted(freq, f))
        near = floor[max(i - 1, 0) : i + 1] if freq[min(i, len(freq) - 1)] != f else floor[i : i + 1]
        if near.any():
            return Value(value, ">=")
    return Value(value)


def psrr_metrics(sim: SimCurve | None, run: MeasuredRun, freqs: list[float]) -> list[Metric]:
    """PSRR (dB) of the sim and the measured run at each frequency in freqs (Hz); the sim's is n/a
    while there is no sim."""
    out = []
    for f in freqs:
        name = f"{f / 1e6:g} MHz" if f >= 1e6 else f"{f / 1e3:g} kHz" if f >= 1e3 else f"{f:g} Hz"
        out.append(
            Metric(
                f"PSRR @ {name}",
                "dB",
                "{:.1f}",
                psrr_at(sim.x, sim.y, f) if sim is not None else Value(None),
                psrr_at(run.x, run.vout, f, run.floor_limited),
            )
        )
    return out


def summary_metrics(summary: SummarySpec, loaded: dict[str, tuple]) -> list[Metric]:
    """Every row of the summary table, from the figures it names (already read and checked)."""
    rows: list[Metric] = []
    if summary.enable is not None:
        rows += enable_metrics(*loaded[summary.enable])
    if summary.enable_sine is not None:
        rows += enable_sine_metrics(*loaded[summary.enable_sine])
    for name in summary.line_regs():
        rows += line_reg_metrics(*loaded[name][1:])
    if summary.load_reg is not None:
        rows += load_reg_metrics(*loaded[summary.load_reg][1:])
    if summary.load_tran is not None:
        rows += transient_metrics(*loaded[summary.load_tran])
    if summary.line_tran is not None:
        rows += transient_metrics(*loaded[summary.line_tran])
    if summary.temp is not None:
        rows += temp_metrics(*loaded[summary.temp])
    if summary.psrr is not None:
        rows += psrr_metrics(*loaded[summary.psrr][1:], summary.psrr_freqs_hz)
    if summary.iq is not None:
        rows += iq_metrics(loaded[summary.iq][2])
    return rows


def _tex(label: str) -> str:
    """'VOUT' and 'VIN' as subscripted math for the drawn table (the CSV keeps plain text)."""
    return label.replace("VOUT", r"$V_{OUT}$").replace("VIN", r"$V_{IN}$")


def save_summary(summary: SummarySpec, rows: list[Metric], sources: str, out_dir: Path) -> list[Path]:
    """<name>.csv (the numbers, plain text) and <name>.pdf / .png (the table in the report's style)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path_csv = out_dir / f"{summary.name}.csv"
    with path_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["metric", "unit", summary.sim_label, summary.measured_label])
        for r in rows:
            w.writerow([r.label, r.unit, r.sim.text(r.fmt), r.measured.text(r.fmt)])
    with plt.rc_context(STYLE):
        fig = summary_figure(summary, rows)
        pdf, png = out_dir / f"{summary.name}.pdf", out_dir / f"{summary.name}.png"
        fig.savefig(
            pdf, metadata={"Title": summary.title or summary.name, "Subject": sources, "CreationDate": None}
        )
        fig.savefig(png, dpi=DPI, metadata={"Description": sources})
    plt.close(fig)
    return [path_csv, pdf, png]


def summary_figure(summary: SummarySpec, rows: list[Metric]):
    """The summary table as a figure, in the report's style; every column as wide as its text, so
    nothing is cut off."""
    with plt.rc_context(STYLE):
        fig, ax = plt.subplots(figsize=(WIDTH_IN, 0.3 + 0.24 * (len(rows) + 1)), layout="constrained")
        ax.axis("off")
        cells = [
            [_tex(r.label), f"{r.sim.text(r.fmt)} {r.unit}", f"{r.measured.text(r.fmt)} {r.unit}"]
            for r in rows
        ]
        table = ax.table(
            cellText=cells,
            colLabels=["", summary.sim_label, summary.measured_label],
            colWidths=[0.5, 0.25, 0.25],
            cellLoc="center",
            loc="upper center",
        )
        table.auto_set_font_size(False)
        table.set_fontsize(8)
        for (r, c), cell in table.get_celld().items():
            cell.set_edgecolor(GRID)
            cell.set_linewidth(0.5)
            cell.set_height(1 / (len(rows) + 1))
            if c == 0:
                cell.get_text().set_horizontalalignment("left")
            if r == 0:
                cell.set_text_props(weight="bold", color=[INK, SIM_COLOR, MEASURED_COLOR][c])
        if summary.title:
            fig.suptitle(summary.title, x=0.01, ha="left", fontsize=10, fontweight="bold", color=INK)
        _fit_columns(fig, table)
    return fig


def _fit_columns(fig, table) -> None:
    """Size each column to its widest text (header included) plus a small fixed padding, and share
    what is left of the table's width equally; a row label that can't fit is an error."""
    fig.draw_without_rendering()
    fig.set_layout_engine("none")  # the layout is settled: keep the panel the size measured here
    cells = table.get_celld()
    ncols = 1 + max(c for _, c in cells)
    total = sum(cells[0, c].get_window_extent().width for c in range(ncols))  # px, the whole table
    pad_px = 6.0 * fig.dpi / 72.0  # 3 pt each side
    need = [
        max(cell.get_text().get_window_extent().width for (_, cc), cell in cells.items() if cc == c)
        + 2 * pad_px
        for c in range(ncols)
    ]
    spare = total - sum(need)
    if spare < 0:
        raise ReportInputError("summary: the table's text is too wide for the page")
    widths = [(n + spare / ncols) / total for n in need]
    table_width = sum(cells[0, k].get_width() for k in range(ncols))  # in axes units, before any change
    for (_, c), cell in cells.items():
        cell.set_width(widths[c] * table_width)
        cell.PAD = pad_px / (widths[c] * total)  # padding as a fraction of the cell's width


def sim_models(sim: SimCurve) -> frozenset[str] | None:
    """The model files and sections the sim's header records ('file.scs:section' each), or None."""
    value = sim.params.get("modelFiles")
    return frozenset(part.strip() for part in value.split(",") if part.strip()) if value else None


def _describe(models: frozenset[str] | None) -> str:
    """'cr018gpii_v1d0.scs: tt, tt_3m, ... (33 sections)', one file per '; ', or 'not recorded'."""
    if models is None:
        return "not recorded in the CSV header"
    by_file: dict[str, list[str]] = {}
    for entry in models:
        file, _, section = entry.partition(":")
        by_file.setdefault(file, []).append(section)
    parts = []
    for file, sections in sorted(by_file.items()):
        shown = sorted(sections, key=lambda x: (len(x), x))
        more = f", ... ({len(sections)} sections)" if len(shown) > 3 else ""
        parts.append(f"{file}: {', '.join(shown[:3])}{more}")
    return "; ".join(parts)


def model_report(loaded: list[tuple[FigureSpec, SimCurve]]) -> tuple[list[str], bool]:
    """Which model library each sim used, grouped: (lines to print, True if they all match)."""
    groups: dict[frozenset[str] | None, list[str]] = {}
    for spec, sim in loaded:
        groups.setdefault(sim_models(sim), []).append(spec.sim.name)
    lines = ["sim model libraries:"]
    for models, files in groups.items():
        lines.append(f"  {_describe(models)}")
        lines.append(f"    {', '.join(sorted(set(files)))}")
    return lines, len(groups) == 1 and None not in groups


def read_figure(spec: FigureSpec) -> tuple[FigureSpec, SimCurve | None, MeasuredRun | IqData]:
    """One figure's inputs, read and checked: (spec, sim, run); iq: (spec, None, its IqData).
    sim is None for a psrr figure without one (the measurement is drawn alone)."""
    if spec.kind == "iq":
        return spec, None, read_iq_for(spec)
    if spec.sim is None:
        return spec, None, read_run_for(spec)
    sim, run = read_sim_for(spec), read_run_for(spec)
    check_pair(spec, sim, run)
    return spec, sim, run


def build(
    specs: list[FigureSpec],
    out_dir: Path,
    *,
    same_models: bool = False,
    summary: SummarySpec | None = None,
) -> tuple[list[Path], list[str]]:
    """Read, check and draw every spec, then the summary table if given (its figures must be among
    specs). All inputs are checked, and the table's numbers worked out, before any file is written.

    Returns the files written and the model-library report. same_models: refuse (nothing written)
    unless every sim records the same model library.
    """
    loaded = [read_figure(spec) for spec in specs]
    sims: list[tuple[FigureSpec, SimCurve]] = []  # every sim read, for the model-library check
    for spec, sim, run in loaded:
        if spec.kind != "iq":
            if sim is not None:  # a psrr figure may have none yet
                sims.append((spec, sim))
            continue
        for path, s in ((spec.sim, run.sim_enabled), (spec.sim_disabled, run.sim_disabled)):
            if s is not None:
                sims.append((spec.model_copy(update={"sim": path}), s))
    report, same = model_report(sims)
    if same_models and sims and not same:  # no sims at all: nothing to compare
        raise ReportInputError(
            "same_models: the sims don't all record the same model library\n" + "\n".join(report)
        )
    rows: list[Metric] = []
    if summary is not None:
        by_name = {spec.name: (spec, sim, run) for spec, sim, run in loaded}
        missing = sorted(set(summary.sources()) - set(by_name))
        if missing:
            raise ReportInputError(
                f"[summary] needs figure(s) {', '.join(missing)}, which aren't being drawn"
            )
        rows = summary_metrics(summary, by_name)
    written = []
    for spec, sim, run in loaded:
        fig = make_iq_figure(spec, run) if spec.kind == "iq" else make_figure(spec, sim, run)
        written += save(fig, spec, out_dir)
    if summary is not None:
        by_name = {spec.name: spec for spec, _, _ in loaded}

        def pair(s: FigureSpec) -> str:
            return f"{s.sim.name if s.sim is not None else 'no sim'} vs {s.measured.name}"

        sources = "; ".join(pair(by_name[n]) for n in summary.sources())
        written += save_summary(summary, rows, sources, out_dir)
    return written, report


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
        manifest = read_manifest(args.manifest)
        same_models, summary = manifest.same_models, manifest.summary
        specs = load_manifest(args.manifest)
        if args.only:
            # a 'both' figure's base name selects both of its figures; the summary's name selects
            # the table and the figures it reads
            only = set(args.only)
            if summary is not None and summary.name in only:
                only |= set(summary.sources())
            else:
                summary = None
            base = {s.name.removesuffix(OWN_AXIS_SUFFIX) for s in specs}
            table = {summary.name} if summary is not None else set()
            unknown = sorted(only - {s.name for s in specs} - base - table)
            if unknown:
                raise ReportInputError(f"no figure named {', '.join(unknown)} in {args.manifest}")
            specs = [s for s in specs if s.name in only or s.name.removesuffix(OWN_AXIS_SUFFIX) in only]
        out = args.out or args.manifest.resolve().parent / "figures"
        written, report = build(specs, out, same_models=same_models, summary=summary)
    except ReportInputError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    for path in written:
        print(f"wrote {path}")
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
