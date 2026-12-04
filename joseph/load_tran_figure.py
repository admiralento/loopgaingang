"""Load-transient figure from a saved `ldo-bench load-tran` run: full capture and a zoom on each edge.

Run from the ldo_bench folder:

    uv run python ../joseph/load_tran_figure.py                 # newest load-tran run
    uv run python ../joseph/load_tran_figure.py <run folder>    # a given run

Layout: columns = load step up / load step down; rows = load current (from DIO 4 and the run's codes),
VOUT over the whole capture, VOUT zoomed on the first ~100 us. Saved to joseph/figures/ and opened.
"""

from __future__ import annotations

import csv
import json
import os
import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
RESULTS = HERE.parent / "ldo_bench" / "results" / "load-tran"
FIG_DIR = HERE / "figures"
RED = "#8C1515"
ORANGE = "#E07020"
GREY = "#555555"
ZOOM_US = (-10.0, 100.0)


def load(run: Path, edge: str) -> tuple[list[float], list[float], list[float]]:
    """t (us), VOUT smoothed (V), DIO 4 (V) for one edge."""
    t, v, ref = [], [], []
    with open(run / f"waveform_{edge}.csv", newline="") as f:
        for row in csv.DictReader(f):
            t.append(float(row["t_s"]) * 1e6)
            v.append(float(row.get("vout_smoothed_v") or row["vout_v"]))
            ref.append(float(row["ref_v"]))
    return t, v, ref


def main() -> int:
    run = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else max(
        (p for p in RESULTS.iterdir() if p.is_dir()), key=lambda p: p.name
    )
    s = json.loads((run / "summary.json").read_text())
    print(f"run: {run.name}  (valid: {s.get('valid')})")

    # load current before / after the step up (mA), from the bank estimate the run used
    i_low = s["edges"]["rising"]["i_from"] * 1e3
    i_high = s["edges"]["rising"]["i_to"] * 1e3

    fig, axes = plt.subplots(
        3, 2, figsize=(12, 8.2), gridspec_kw={"height_ratios": [1, 2.2, 2.2]}
    )
    peaks: dict[str, float] = {}
    for col, edge, title in ((0, "rising", "Load step up"), (1, "falling", "Load step down")):
        t, v, ref = load(run, edge)
        pre = [x for x, tt in zip(v, t) if tt < 0]
        v0 = sum(pre) / len(pre)
        hi = max(ref)
        i = [i_low + (i_high - i_low) * (r > hi / 2) for r in ref]
        k_pk = max(range(len(v)), key=lambda k: abs(v[k] - v0) if 0 <= t[k] <= ZOOM_US[1] else -1)
        peaks[edge] = (v[k_pk] - v0) * 1e3  # mV from the pre-step level

        ax_i, ax_v, ax_z = axes[0][col], axes[1][col], axes[2][col]
        ax_i.plot(t, i, color=ORANGE, lw=2)
        ax_i.set_ylabel("Load (mA)", fontsize=12)
        ax_i.set_ylim(-2, i_high + 4)
        ax_i.set_title(f"{title}: {i[0]:.0f} → {i[-1]:.0f} mA", fontsize=15, fontweight="bold")

        ax_v.plot(t, v, color=RED, lw=1.8)
        ax_v.set_ylabel("VOUT (V)", fontsize=12)
        ax_v.set_xlabel("Time from load step (µs)", fontsize=12)

        zk = [k for k, tt in enumerate(t) if ZOOM_US[0] <= tt <= ZOOM_US[1]]
        ax_z.plot([t[k] for k in zk], [v[k] for k in zk], color=RED, lw=2)
        ax_z.plot(t[k_pk], v[k_pk], "o", color=RED)
        ax_z.annotate(
            f"{(v[k_pk] - v0) * 1e3:+.1f} mV",
            xy=(t[k_pk], v[k_pk]),
            xytext=(12, 0),
            textcoords="offset points",
            fontsize=12,
            va="center",
        )
        ax_z.set_xlim(*ZOOM_US)
        ax_z.set_ylabel("VOUT (V), zoom", fontsize=12)
        ax_z.set_xlabel("Time from load step (µs)", fontsize=12)

        for a in (ax_i, ax_v, ax_z):
            a.axvline(0, color=GREY, lw=0.8, ls=":")
            a.grid(True, color="#e0e0e0")
            a.spines[["top", "right"]].set_visible(False)
            a.tick_params(labelsize=11)
        ax_i.set_xlim(t[0], t[-1])
        ax_v.set_xlim(t[0], t[-1])

    fig.text(
        0.01,
        0.01,
        f"VIN {s.get('vin', 1.8):.2f} V | load {i_low:.0f} ↔ {i_high:.0f} mA | "
        f"step up {peaks['rising']:+.1f} mV, step down {peaks['falling']:+.1f} mV"
        f" | VOUT on AD2 scope 1 (OUTA), averaged | run {run.name}",
        fontsize=9.5,
        color="#444444",
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    FIG_DIR.mkdir(exist_ok=True)
    out = FIG_DIR / f"load_tran_{run.name}_{time.strftime('%H%M%S')}.png"
    fig.savefig(out, dpi=200)
    print(f"Saved: {out}")
    if sys.platform == "win32":
        os.startfile(out)  # noqa: S606 - open it in the default image viewer
    return 0


if __name__ == "__main__":
    sys.exit(main())
