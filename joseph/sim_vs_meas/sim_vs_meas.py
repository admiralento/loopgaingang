"""Side-by-side: schematic simulation (maestro_372b_jk) vs. lab measurement (loopgaingang char_results)."""
import csv, json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = Path(__file__).resolve().parent
OUT = str(HERE) + "/"
SIM = str(HERE / "data") + "/"
LAB = str(HERE.parents[1] / "char_results") + "/"
RUN_EN = LAB + "20261202-193440_JAFWAK_enable-startup/"
RUN_IQ = LAB + "20261113-164519_JAFWAK_iq/"
RUN_LR = LAB + "20261117-181032_JAFWAK_line-reg/"
RUN_PS = LAB + "20261120-143925_JAFWAK_psrr/"

SIMC, LABC, INK, GRAY = "#8C1515", "#1f5fa8", "#1a1a1a", "#7a7a7a"
plt.rcParams.update({"font.family": "Arial", "font.size": 12.5, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.edgecolor": "#444", "axes.grid": True, "grid.color": "#dddddd", "grid.linewidth": 0.6,
                     "lines.linewidth": 2})


def load_txt(name):
    xs, ys = [], []
    for line in open(SIM + name):
        p = line.split()
        if len(p) >= 2:
            try:
                xs.append(float(p[0])); ys.append(float(p[1]))
            except ValueError:
                pass
    return np.array(xs), np.array(ys)


def load_csv(path, *cols):
    rows = list(csv.DictReader(open(path)))
    return [np.array([float(r[c]) for r in rows]) for c in cols]


def cross(t, y, lvl, after, rising):
    m = t > after
    tt, yy = t[m], y[m]
    s = (yy >= lvl) if rising else (yy <= lvl)
    i = int(np.argmax(s))
    if not s[i]:
        return np.nan
    if i == 0:
        return tt[0]
    return tt[i - 1] + (lvl - yy[i - 1]) * (tt[i] - tt[i - 1]) / (yy[i] - yy[i - 1])


def edge_times(t, en, vo, vfin, rising, after):
    """EN crossing 0.9 V -> VOUT reaching 99 % (rising) or 10 % (falling). Same rule for sim and lab."""
    te = cross(t, en, 0.9, after, rising)
    tv = cross(t, vo, (0.99 if rising else 0.10) * vfin, te, rising)
    return te, tv


R = {}
# ---------------- start-up / shutdown ----------------
ts, vs = load_txt("en_vout.txt"); _, es = load_txt("en_en.txt")
vfin_s = np.interp(0.29, ts, vs)
te_su_s, tv_su_s = edge_times(ts, es, vs, vfin_s, True, 0.45)
te_sd_s, tv_sd_s = edge_times(ts, es, vs, vfin_s, False, 0.25)

tr, vr, er = load_csv(RUN_EN + "waveform_rising.csv", "t_s", "vout_v", "en_in_v")
tf, vf, ef = load_csv(RUN_EN + "waveform_falling.csv", "t_s", "vout_v", "en_in_v")
vfin_m = np.median(vf[tf < 0])
te_su_m, tv_su_m = edge_times(tr, er, vr, np.median(vr[-200:]), True, tr[0])
te_sd_m, tv_sd_m = edge_times(tf, ef, vf, vfin_m, False, tf[0])
R["startup_ms"] = ((tv_su_s - te_su_s) * 1e3, (tv_su_m - te_su_m) * 1e3)
R["shutdown_ms"] = ((tv_sd_s - te_sd_s) * 1e3, (tv_sd_m - te_sd_m) * 1e3)
R["vout_V"] = (vfin_s, vfin_m)
lab_en = json.load(open(RUN_EN + "summary.json"))
R["load_mA_enable"] = (1.204 / 229 * 1e3, lab_en["i_load_a"] * 1e3)

# ---------------- quiescent current ----------------
st, vin_iq, iq = [], [], []
for r in csv.DictReader(open(RUN_IQ + "data.csv")):
    if r["state"] == "enabled":
        vin_iq.append(float(r["vin_v"])); iq.append(float(r["current_a"]))
vin_iq, iq = np.array(vin_iq), np.array(iq)
iq_lab = np.interp(1.8, vin_iq, iq) * 1e6
R["iq_uA"] = (132.2855 - 100.0, iq_lab - 1.20)        # lab: remove the 1.20 uA drawn by the 1 Mohm scope probe

# ---------------- dropout ----------------
def dropout(vin, vout):
    vreg = np.interp(1.8, vin, vout)
    vd = cross(vin, vout, 0.99 * vreg, 0, True)
    return (vd - np.interp(vd, vin, vout)) * 1e3, vd, vreg

vin_s, vout_s = load_txt("lr1.txt")
vin_m, vout_m = load_csv(RUN_LR + "data.csv", "vin_v", "vout_v")
o = np.argsort(vin_m); vin_m, vout_m = vin_m[o], vout_m[o]
do_s = dropout(vin_s, vout_s); do_m = dropout(vin_m, vout_m)
R["dropout_mV_1mA"] = (do_s[0], do_m[0])
R["dropout_mV_1mA_lab_script"] = json.load(open(RUN_LR + "summary.json"))["dropout_voltage"] * 1e3

# ---------------- PSRR ----------------
fs, ps = load_txt("psrr.txt")
fm, pm, flim = [], [], []
for r in csv.DictReader(open(RUN_PS + "data.csv")):
    fm.append(float(r["frequency_hz"])); pm.append(float(r["psrr_db"])); flim.append(r["floor_limited"] == "True")
fm, pm = np.array(fm), np.array(pm)
for fx in (100, 1e3, 1e4, 1e5, 1e6):
    R[f"psrr_dB_{fx:g}Hz"] = (float(np.interp(np.log10(fx), np.log10(fs), ps)), float(np.interp(np.log10(fx), np.log10(fm), pm)))

# input current during the enable edges (sim: -I(V0) incl. load; lab: (INA-INB)/0.1 ohm across R13)
_, ivs = load_txt("en_ivdd.txt")
tri, iri = load_csv(RUN_EN + "waveform_rising_iin.csv", "t_s", "iin_a")
tfi, ifi = load_csv(RUN_EN + "waveform_falling_iin.csv", "t_s", "iin_a")
def smooth(y, n=9):
    return np.convolve(y, np.ones(n) / n, mode="same")
R["iin_on_mA"] = (float(np.interp(te_su_s + 15e-3, ts, ivs)) * 1e3, float(np.median(iri[-200:])) * 1e3)
R["iin_off_uA"] = (float(np.interp(te_sd_s + 15e-3, ts, ivs)) * 1e6, float(np.median(ifi[-200:])) * 1e6)
R["iin_peak_on_mA"] = (float(ivs[(ts > te_su_s) & (ts < te_su_s + 15e-3)].max()) * 1e3, float(iri.max()) * 1e3)

json.dump({k: v for k, v in R.items()}, open(OUT + "sim_vs_meas.json", "w"), indent=1, default=float)

# ---------------- table (CSV + PNG) ----------------
rows = [
    ("Start-up time (EN to 99 % V$_{OUT}$)", "ms", "startup_ms", "{:.2f}"),
    ("Shutdown time (EN to 10 % V$_{OUT}$)", "ms", "shutdown_ms", "{:.2f}"),
    ("Input current, enabled (~5 mA load)", "mA", "iin_on_mA", "{:.2f}"),
    ("Inrush peak at start-up", "mA", "iin_peak_on_mA", "{:.1f}"),
    ("Quiescent current @ 1.8 V", "µA", "iq_uA", "{:.1f}"),
    ("Dropout @ 1 mA (V$_{OUT}$ −1 %)", "mV", "dropout_mV_1mA", "{:.0f}"),
    ("PSRR @ 100 Hz", "dB", "psrr_dB_100Hz", "{:.1f}"),
    ("PSRR @ 10 kHz", "dB", "psrr_dB_10000Hz", "{:.1f}"),
    ("PSRR @ 100 kHz", "dB", "psrr_dB_100000Hz", "{:.1f}"),
    ("PSRR @ 1 MHz", "dB", "psrr_dB_1e+06Hz", "{:.1f}"),
    ("V$_{OUT}$ (EN high)", "V", "vout_V", "{:.3f}"),
]
with open(OUT + "sim_vs_meas.csv", "w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh); w.writerow(["Metric", "Unit", "Simulation (schematic)", "Measured (lab)"])
    for name, unit, key, fmt in rows:
        w.writerow([name.replace("$_{OUT}$", "OUT"), unit, fmt.format(R[key][0]), fmt.format(R[key][1])])

fig, ax = plt.subplots(figsize=(8.6, 5.2)); ax.axis("off")
cell = [[n, fmt.format(R[k][0]) + " " + u, fmt.format(R[k][1]) + " " + u] for n, u, k, fmt in rows]
tb = ax.table(cellText=cell, colLabels=["", "Simulation", "Measured"], loc="center", cellLoc="center",
              colWidths=[0.52, 0.22, 0.22])
tb.auto_set_font_size(False); tb.set_fontsize(12.5); tb.scale(1, 1.75)
for (r, c), cl in tb.get_celld().items():
    cl.set_edgecolor("#cccccc"); cl.set_linewidth(0.6)
    if c == 0:
        cl._loc = "left"; cl.set_text_props(ha="left")
    if r == 0:
        cl.set_text_props(weight="bold", color=[INK, SIMC, LABC][c]); cl.set_facecolor("#f4f4f4")
fig.savefig(OUT + "sim_vs_meas_table.png", dpi=250, bbox_inches="tight", transparent=True)

# ---------------- overlay figure ----------------
fig, axs = plt.subplots(3, 2, figsize=(12, 12), gridspec_kw=dict(hspace=0.42, wspace=0.25))
a = axs[0, 0]
m = (ts > te_su_s - 1e-3) & (ts < te_su_s + 12e-3)
a.plot((ts[m] - te_su_s) * 1e3, vs[m], color=SIMC, label="Simulation")
a.plot((tr - te_su_m) * 1e3, vr, color=LABC, label="Measured")
a.set_xlim(-1, 12); a.set_xlabel("Time after EN rises (ms)"); a.set_ylabel("V$_{OUT}$ (V)")
a.set_title(f"Start-up: {R['startup_ms'][0]:.2f} ms sim, {R['startup_ms'][1]:.2f} ms meas", fontsize=12.5, color=INK)
a.legend(frameon=False, loc="center right")

a = axs[0, 1]
m = (ts > te_sd_s - 1e-3) & (ts < te_sd_s + 15e-3)
a.plot((ts[m] - te_sd_s) * 1e3, vs[m], color=SIMC, label="Simulation")
a.plot((tf - te_sd_m) * 1e3, vf, color=LABC, label="Measured")
a.set_xlim(-1, 15); a.set_xlabel("Time after EN falls (ms)"); a.set_ylabel("V$_{OUT}$ (V)")
a.set_title(f"Shutdown: {R['shutdown_ms'][0]:.2f} ms sim, {R['shutdown_ms'][1]:.2f} ms meas", fontsize=12.5, color=INK)
a.legend(frameon=False, loc="upper right")

for col, (t0s, tm, im, lab) in enumerate(((te_su_s, tri, iri, "rises"), (te_sd_s, tfi, ifi, "falls"))):
    a = axs[1, col]
    m = (ts > t0s - 2e-3) & (ts < t0s + 16e-3)
    a.plot((tm - (te_su_m if col == 0 else te_sd_m)) * 1e3, smooth(im) * 1e3, color=LABC, lw=1.4, label="Measured", zorder=1)
    a.plot((ts[m] - t0s) * 1e3, ivs[m] * 1e3, color=SIMC, label="Simulation", zorder=2)
    h, l = a.get_legend_handles_labels(); a.legend(h[::-1], l[::-1], frameon=False, loc="upper right")
    a.set_xlim(-1, 15); a.set_xlabel(f"Time after EN {lab} (ms)"); a.set_ylabel("I$_{IN}$ (mA)")
axs[1, 0].set_title(f"Input current, start-up: {R['iin_on_mA'][0]:.2f} mA sim, {R['iin_on_mA'][1]:.2f} mA meas (on)", fontsize=12.5, color=INK)
axs[1, 1].set_title("Input current, shutdown", fontsize=12.5, color=INK)

a = axs[2, 0]
a.plot(vin_s, vout_s, color=SIMC, label="Simulation")
a.plot(vin_m, vout_m, color=LABC, label="Measured")
a.plot([do_s[1]], [0.99 * do_s[2]], "o", ms=7, color=SIMC); a.plot([do_m[1]], [0.99 * do_m[2]], "o", ms=7, color=LABC)
a.set_xlabel("V$_{IN}$ (V)"); a.set_ylabel("V$_{OUT}$ (V)"); a.set_xlim(1.25, 1.9)
a.set_title(f"Dropout @ 1 mA: {R['dropout_mV_1mA'][0]:.0f} mV sim, {R['dropout_mV_1mA'][1]:.0f} mV meas", fontsize=12.5, color=INK)
a.legend(frameon=False, loc="lower right")

a = axs[2, 1]
a.semilogx(fs, ps, color=SIMC, label="Simulation")
a.semilogx(fm, pm, "o-", ms=6, color=LABC, label="Measured")
a.set_xlim(10, 1e8); a.set_ylim(0, 70); a.set_xlabel("Frequency (Hz)"); a.set_ylabel("PSRR (dB)")
a.set_title(f"PSRR @ 10 kHz: {R['psrr_dB_10000Hz'][0]:.1f} dB sim, {R['psrr_dB_10000Hz'][1]:.1f} dB meas", fontsize=12.5, color=INK)
a.legend(frameon=False, loc="lower left")
fig.savefig(OUT + "sim_vs_meas_plots.png", dpi=220, bbox_inches="tight")

for k, v in R.items():
    print(f"{k:28s}", v)
