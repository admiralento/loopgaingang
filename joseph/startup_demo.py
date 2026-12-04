"""JAFWAK startup / shutdown measurement, step by step (for a recorded demo).

Run it from the ldo_bench folder (VS Code terminal):

    cd ldo_bench
    uv run python ../joseph/startup_demo.py

It stops before each step and waits for Enter, so you can explain what comes next:

  Step 1  Find the instruments          ldo-bench discover (reads IDs only, no power)
  Step 2  Talk to them directly         SCPI over RS-232: *IDN? and settings, read-only, no power
  Step 3  Run the startup measurement   ldo-bench enable-startup --window-ms 20 -v
                                        (VIN 1.8 V, 10 mA limit, 4.6 mA load, 8 averages; the bench
                                        code applies every safety limit and turns everything off at
                                        the end; -v prints each command as it is sent)
  Step 4  The measurement table         from the run's summary.json, next to the Cadence simulation
  Step 5  The figure                    slide-12 style, saved to joseph/figures/ and opened

Options:
  --psu COM4 --scope COM6   serial ports (what `ldo-bench discover` found on 2026-12-02)
  --quiet                   step 3 without -v (no command log)
  --no-run                  skip steps 1-3 and report the newest saved run
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from ldo_bench.instruments.transports import SerialSettings, open_transport

REPO = Path(__file__).resolve().parents[1]
BENCH = REPO / "ldo_bench"
RESULTS = BENCH / "results" / "enable-startup"
SIM_CSV = REPO / "sim_results" / "en_tran.csv"
FIG_DIR = Path(__file__).resolve().parent / "figures"

WINDOW_MS = 20
RED = "#8C1515"
GREY = "#555555"

# How each instrument's RS-232 port is set (matches configs/jafwak.toml and the front panels)
PSU_SERIAL = SerialSettings(baud=9600, parity="none", stopbits=2, flow="dsr-pacing")
SCOPE_SERIAL = SerialSettings(baud=9600, parity="none", stopbits=1, flow="dsrdtr")


def step(n: int, title: str) -> None:
    print(f"\n{'=' * 70}\nSTEP {n}: {title}\n{'=' * 70}")
    input("Press Enter to run it... ")


# --------------------------------------------------------------------------- step 1
def find_instruments() -> None:
    subprocess.call(["uv", "run", "ldo-bench", "discover"], cwd=BENCH)


# --------------------------------------------------------------------------- step 2
def talk(t, cmd: str) -> None:
    """Send one query and show it as  ->  command  /  <-  reply."""
    print(f"  -> {cmd}")
    print(f"  <- {t.query(cmd)}")


def talk_directly(psu_port: str, scope_port: str) -> None:
    """Read-only SCPI conversation with the supply and the scope. Nothing is turned on."""
    print(f"\nPower supply (Agilent E3648A) on serial:{psu_port}, 9600 baud 8N2:")
    psu = open_transport(f"serial:{psu_port}", timeout=5.0, serial=PSU_SERIAL)
    try:
        psu.write("SYST:REM")  # remote mode, so it answers
        print("  -> SYST:REM          (take remote control)")
        talk(psu, "*IDN?")
        talk(psu, "VOLT?")  # setpoint (V)
        talk(psu, "CURR?")  # current limit (A)
        talk(psu, "OUTP?")  # 0 = output off
        psu.write("SYST:LOC")
        print("  -> SYST:LOC          (hand the front panel back)")
    finally:
        psu.close()

    print(f"\nOscilloscope (Agilent 54621A) on serial:{scope_port}, 9600 baud 8N1, DTR handshake:")
    scope = open_transport(f"serial:{scope_port}", timeout=5.0, serial=SCOPE_SERIAL)
    try:
        scope.write("")
        scope.write("*CLS")  # clear old errors, so :SYSTem:ERRor? below is about this session
        print("  -> *CLS              (clear the error queue)")
        talk(scope, "*IDN?")
        talk(scope, ":TRIGger:EDGE:SOURce?")
        talk(scope, ":TRIGger:EDGE:LEVel?")
        talk(scope, ":CHANnel1:PROBe?")
        talk(scope, ":SYSTem:ERRor?")
    finally:
        scope.close()
    print("\nThe AD2 is on USB and is driven through Digilent's WaveForms library, not text commands.")


# --------------------------------------------------------------------------- step 3
def run_measurement(verbose: bool, yes: bool) -> tuple[int, float]:
    cmd = ["uv", "run", "ldo-bench", "enable-startup", "--window-ms", str(WINDOW_MS)]
    if verbose:
        cmd.append("-v")
    if yes:
        cmd.append("--yes")
    print("\n$ " + " ".join(cmd))
    if not yes:
        print('It prints the wiring and asks "Is the bench wired like this?": type y and Enter.\n', flush=True)
    started = time.time()
    return subprocess.call(cmd, cwd=BENCH), started


def newest_run(after: float = 0.0) -> Path:
    runs = [p for p in RESULTS.iterdir() if p.is_dir() and p.stat().st_mtime >= after]
    if not runs:
        sys.exit(f"No enable-startup result in {RESULTS}" + (" from this run" if after else ""))
    return max(runs, key=lambda p: p.name)


# --------------------------------------------------------------------------- step 4
def sim_edges() -> dict[str, dict[str, float]]:
    """VOUT timing after the first rising and falling enable edge of the Cadence export."""
    with open(SIM_CSV, newline="") as f:
        rows = list(csv.reader(f))[1:]
    t = [float(r[0]) for r in rows]
    vout = [float(r[1]) for r in rows]
    en = [float(r[3]) for r in rows]
    out: dict[str, dict[str, float]] = {}
    for i in range(1, len(t)):
        if (en[i - 1] < 0.9) == (en[i] < 0.9):
            continue
        edge = "rising" if en[i] >= 0.9 else "falling"
        if edge in out:
            continue
        t0, v0 = t[i], vout[i - 1]
        seg = [(t[j] - t0, vout[j]) for j in range(i, len(t)) if t[j] - t0 <= 0.02]
        v1 = seg[-1][1]
        lo, hi = v0 + 0.1 * (v1 - v0), v0 + 0.9 * (v1 - v0)
        up = v1 > v0
        t10 = next(dt for dt, v in seg if (v >= lo if up else v <= lo))
        t90 = next(dt for dt, v in seg if (v >= hi if up else v <= hi))
        out[edge] = {"before": v0, "after": v1, "t10": t10, "rise_time": t90 - t10}
    return out


def ms(x: float | None) -> str:
    return "n/a" if x is None or math.isnan(x) else f"{x * 1e3 + 0.0:.2f} ms"


def ma(x: float | None) -> str:
    if x is None or math.isnan(x):
        return "n/a"
    return f"{(abs(x) if abs(x) < 5e-5 else x) * 1e3:.1f} mA"


def volts(a: float, b: float) -> str:
    return f"{abs(a) if abs(a) < 5e-4 else a:.3f} -> {abs(b) if abs(b) < 5e-4 else b:.3f} V"


def print_table(run: Path, s: dict, sim: dict) -> None:
    r, f = s["edges"]["rising"], s["edges"]["falling"]
    rv, fv, ri, fi = r["vout"], f["vout"], r["iin"], f["iin"]
    sr, sf = sim.get("rising", {}), sim.get("falling", {})
    nan = float("nan")
    rows = [
        ("STARTUP (enable on)", None, None),
        ("Turn-on delay (enable -> 10 % VOUT)", ms(rv["t10"]), ms(sr.get("t10"))),
        ("Rise time (10 % -> 90 %)", ms(rv["rise_time"]), ms(sr.get("rise_time"))),
        ("Startup time (enable -> settled, 2 %)", ms(rv["t_settle"]), "-"),
        ("VOUT", volts(rv["before"], rv["after"]), volts(sr.get("before", nan), sr.get("after", nan))),
        ("Overshoot", f"{rv['overshoot'] * 100:.2f} %", "-"),
        ("Inrush current peak (approx.)", ma(ri["peak"]), "-"),
        ("Input current after (approx.)", ma(ri["after"]), "-"),
        ("SHUTDOWN (enable off)", None, None),
        ("Delay (enable -> 10 % drop)", ms(fv["t10"]), ms(sf.get("t10"))),
        ("Fall time (90 % -> 10 %)", ms(fv["rise_time"]), ms(sf.get("rise_time"))),
        ("Turn-off time (enable -> settled)", ms(fv["t_settle"]), "-"),
        ("VOUT", volts(fv["before"], fv["after"]), volts(sf.get("before", nan), sf.get("after", nan))),
        ("Input current (approx.)", f"{ma(fi['before'])} -> {ma(fi['after'])}", "-"),
    ]
    w0 = max(len(a) for a, _, _ in rows) + 4
    w1 = max(len(b or "") for _, b, _ in rows) + 3
    line = "-" * (w0 + w1 + 22)
    print("\n" + line)
    print(f"JAFWAK startup / shutdown   |   run: {run.name}")
    print(
        f"VIN {s['vin']:.2f} V   load {s['i_load_a'] * 1e3:.1f} mA (code {s['load_code']})   "
        f"{s['averages']} averages   valid: {'YES' if s['valid'] else 'NO'}"
    )
    print(line)
    print(f"{'Measurement':<{w0}}{'Measured':<{w1}}Simulation (1 mA, TT)")
    print(line)
    for a, b, c in rows:
        if b is None:
            print(f"\n{a}")
        else:
            print(f"  {a:<{w0 - 2}}{b:<{w1}}{c}")
    print(line)
    if not s["valid"]:
        print("NOT A VALID MEASUREMENT. Setup problems:")
        for edge in ("rising", "falling"):
            for issue in s["edges"][edge]["issues"]:
                print(f"  - {edge}: {issue}")
    print(
        "Timing: VOUT on the AD2. Currents: 54621A across R13 (0.1 ohm), below its 25 mA resolution,\n"
        "so approximate. The simulation is at a 1 mA load, the bench at 4.6 mA."
    )
    print(line)


# --------------------------------------------------------------------------- step 5
def load_wave(run: Path, edge: str) -> tuple[list[float], list[float], list[float]]:
    t, vout, en = [], [], []
    with open(run / f"waveform_{edge}.csv", newline="") as f:
        for row in csv.DictReader(f):
            t.append(float(row["t_s"]) * 1e3)
            vout.append(float(row["vout_v"]))
            en.append(float(row["en_in_v"]))
    return t, vout, en


def load_current(run: Path, edge: str) -> tuple[list[float], list[float]] | None:
    """Input current from the 54621A (ms, mA), or None if the run has none."""
    path = run / f"waveform_{edge}_iin.csv"
    if not path.exists():
        return None
    t, i = [], []
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            t.append(float(row["t_s"]) * 1e3)
            i.append(float(row["iin_a"]) * 1e3)
    return t, i


def make_figure(run: Path, s: dict) -> Path:
    rv, fv = s["edges"]["rising"]["vout"], s["edges"]["falling"]["vout"]
    fig, axes = plt.subplots(2, 2, figsize=(12, 7.6), sharex=True, gridspec_kw={"height_ratios": [3, 2]})
    span = (-0.5, WINDOW_MS * 0.75)
    for col, edge, title in ((0, "rising", "Startup"), (1, "falling", "Shutdown")):
        ax, axi = axes[0][col], axes[1][col]

        t, vout, en = load_wave(run, edge)
        keep = [i for i, x in enumerate(t) if span[0] <= x <= span[1]]
        ax.plot([t[i] for i in keep], [en[i] for i in keep], "--", color=GREY, lw=2.5, label="Enable")
        ax.plot([t[i] for i in keep], [vout[i] for i in keep], color=RED, lw=2.5, label="VOUT")
        ax.set_title(title, fontsize=16, fontweight="bold")
        ax.set_ylabel("Voltage (V)", fontsize=13)
        ax.set_ylim(-0.05, 2.0)
        ax.legend(fontsize=13, frameon=False, loc="center right")

        cur = load_current(run, edge)
        if cur is None:
            axi.text(0.5, 0.5, "input current not measured", transform=axi.transAxes, ha="center", color=GREY)
        else:
            ti, ii = cur
            keep = [k for k, x in enumerate(ti) if span[0] <= x <= span[1]]
            axi.plot([ti[k] for k in keep], [ii[k] for k in keep], color="#E07020", lw=1.5, label="Input current")
            axi.legend(fontsize=12, frameon=False, loc="center right")
            if edge == "rising" and keep:
                k = max(keep, key=lambda k: ii[k])  # the inrush peak, where it really is
                axi.annotate(
                    f"inrush peak ~{ii[k]:.0f} mA",
                    xy=(ti[k], ii[k]),
                    xytext=(1.0, ii[k] * 0.75),
                    fontsize=12,
                    arrowprops={"arrowstyle": "->", "color": GREY},
                )
        axi.set_ylabel("Current (mA)", fontsize=13)
        axi.set_xlabel("Time from enable edge (ms)", fontsize=13)

        for a in (ax, axi):
            a.axvline(0, color=GREY, lw=0.8, ls=":")
            a.set_xlim(*span)
            a.grid(True, color="#e0e0e0")
            a.spines[["top", "right"]].set_visible(False)
            a.tick_params(labelsize=12)

    fig.text(
        0.01,
        0.01,
        f"{s['vin']:.1f} V VIN | {s['i_load_a'] * 1e3:.1f} mA load | {s['averages']} averages | "
        f"startup: {rv['t10'] * 1e3:.2f} ms delay, {rv['rise_time'] * 1e3:.2f} ms rise, settled "
        f"{rv['t_settle'] * 1e3:.2f} ms | shutdown: {fv['rise_time'] * 1e3:.2f} ms fall, settled "
        f"{fv['t_settle'] * 1e3:.2f} ms" + ("" if s["valid"] else "  |  NOT VALID"),
        fontsize=10,
        color="#444444",
    )
    fig.tight_layout(rect=(0, 0.035, 1, 1))
    FIG_DIR.mkdir(exist_ok=True)
    # a new name each time: an older copy may still be open (and locked) in the image viewer
    out = FIG_DIR / f"startup_shutdown_{run.name}_{time.strftime('%H%M%S')}.png"
    fig.savefig(out, dpi=200)
    plt.close(fig)
    return out


# --------------------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--psu", default="COM4", help="power supply serial port (default COM4)")
    ap.add_argument("--scope", default="COM6", help="54621A serial port (default COM6)")
    ap.add_argument("--quiet", action="store_true", help="step 3 without the command log")
    ap.add_argument("--no-run", action="store_true", help="skip steps 1-3; report the newest saved run")
    ap.add_argument("--yes", action="store_true", help="don't ask to confirm the wiring in step 3")
    args = ap.parse_args()

    code = 0
    if args.no_run:
        run = newest_run()
    else:
        step(1, "Find the instruments (reads their IDs, nothing is powered)")
        find_instruments()

        step(2, "Talk to them directly: SCPI text commands over RS-232 (read-only)")
        talk_directly(args.psu, args.scope)

        step(3, "Run the startup measurement on the board (VIN 1.8 V, 4.6 mA load)")
        code, started = run_measurement(verbose=not args.quiet, yes=args.yes)
        if code not in (0, 3):  # 3 = it ran but found a setup problem: still worth showing
            print(f"\nThe bench run failed (exit code {code}); nothing to report.")
            return code
        run = newest_run(after=started - 1)

    s = json.loads((run / "summary.json").read_text())
    step(4, "The measurements")
    print_table(run, s, sim_edges())

    step(5, "The figure: VOUT and enable (AD2), input current (54621A)")
    fig = make_figure(run, s)
    print(f"Saved: {fig}")
    if sys.platform == "win32":
        os.startfile(fig)  # noqa: S606 - open it in the default image viewer
    print("\nDone. Everything is off (the bench turns VIN and the enable off at the end of step 3).")
    return code


if __name__ == "__main__":
    sys.exit(main())
