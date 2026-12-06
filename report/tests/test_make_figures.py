"""make_figures.py: Cadence CSVs and ldo-bench runs in, sim-vs-measured figures out, nothing altered."""

import csv
import json
from pathlib import Path

import numpy as np
import pytest

import make_figures as mf

REPO = Path(__file__).resolve().parents[2]


# --- helpers: fake inputs --------------------------------------------------------------------
def sim_csv(tmp_path: Path, text: str, name: str = "sim.csv") -> Path:
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


LINE_SIM = "/vout (iload=0.001) X,/vout (iload=0.001) Y\n1.7,1.199\n1.8,1.2038\n1.9,1.2085\n"
LOAD_SIM = "/vout (modelFiles=tsmc180.scs:TT) X,/vout (modelFiles=tsmc180.scs:TT) Y\n0.001,1.2039\n0.01,1.2028\n0.02,1.2017\n"


def run_folder(
    tmp_path: Path,
    kind: str = "line-reg",
    *,
    name: str | None = None,
    valid: bool = True,
    sim: bool = False,
    i_load: float = 0.001,
    rows: list[dict] | None = None,
) -> Path:
    """A saved ldo-bench run as the bench writes it: meta.json, summary.json, data.csv."""
    folder = tmp_path / (name or f"20261117-181032_JAFWAK_{kind}")
    folder.mkdir()
    (folder / "meta.json").write_text(json.dumps({"test": kind, "sim": sim}))
    summary = {
        "valid": valid,
        "issues": [] if valid else ["probe off VOUT"],
        "vin_set": 1.8,
        "i_load_a": i_load,
    }
    (folder / "summary.json").write_text(json.dumps(summary))
    xcol = "i_est_a" if kind == "load-reg" else "vin_v"
    if rows is None:
        xs = [0.0, 0.01, 0.02] if kind == "load-reg" else [1.9, 1.8, 1.7]  # line-reg sweeps down
        rows = [{xcol: x, "vout_v": 1.19 + 0.01 * k} for k, x in enumerate(xs)]
    cols = list(rows[0])
    lines = [",".join(cols)] + [",".join(str(r[c]) for c in cols) for r in rows]
    (folder / "data.csv").write_text("\n".join(lines) + "\n")
    return folder


def spec(tmp_path: Path, kind: str = "line-reg", **kw) -> mf.FigureSpec:
    fields = {
        "name": "fig",
        "kind": kind,
        "title": "T",
        "sim": sim_csv(tmp_path, LINE_SIM if kind == "line-reg" else LOAD_SIM),
        "measured": run_folder(tmp_path, kind),
    } | kw
    return mf.FigureSpec(**fields)


# --- Cadence CSV -----------------------------------------------------------------------------
def test_reads_a_cadence_export(tmp_path):
    c = mf.read_sim_csv(sim_csv(tmp_path, LINE_SIM))
    assert c.signal == "/vout" and c.params == {"iload": "0.001"}
    assert c.x.tolist() == [1.7, 1.8, 1.9] and c.y.tolist() == [1.199, 1.2038, 1.2085]  # untouched


def test_reads_the_files_in_sim_results():
    for name in ("load_reg.csv", "line_reg_iload_0.001.csv", "load_tran.csv", "line_tran.csv", "temp.csv"):
        c = mf.read_sim_csv(REPO / "sim_results" / name)
        assert c.signal == "/vout" and len(c.x) > 30


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a,b\n1,2\n3,4\n", "isn't a Cadence"),
        ("/vout X,/vout Y,/x Y\n1,2,3\n2,3,4\n", "pairs of columns"),
        ("/vout (iload=0.001) X,/vout (iload=0.02) Y\n1,2\n2,3\n", "different waveforms"),
        ("/vout X,/vout Y\n1,2\n2,oops\n", "not a number"),
        ("/vout X,/vout Y\n1,2\n2,nan\n", "NaN or infinite"),
        ("/vout X,/vout Y\n1,2\n1,3\n", "increase strictly"),
        ("/vout X,/vout Y\n2,2\n1,3\n", "increase strictly"),
        ("/vout X,/vout Y\n1,2\n", "at least two points"),
        ("/vout X,/vout Y\n1,2\n2\n", "expected 2 values"),
    ],
)
def test_malformed_sim_csv_is_refused(tmp_path, text, message):
    with pytest.raises(mf.ReportInputError, match=message):
        mf.read_sim_csv(sim_csv(tmp_path, text))


def test_missing_sim_file(tmp_path):
    with pytest.raises(mf.ReportInputError, match="no sim file"):
        mf.read_sim_csv(tmp_path / "nope.csv")


# --- Measured runs ---------------------------------------------------------------------------
def test_reads_a_run_sorted_by_x(tmp_path):
    r = mf.read_run(run_folder(tmp_path), "line-reg")
    assert r.x.tolist() == [1.7, 1.8, 1.9]
    assert r.vout.tolist() == pytest.approx([1.21, 1.20, 1.19])  # each VOUT stays with its VIN


@pytest.mark.parametrize(
    ("kw", "message"),
    [
        ({"name": "20261117-181032_JAFWAK_line-reg_INVALID"}, "INVALID run"),
        ({"name": "20261117-181032_JAFWAK_line-reg_SIM"}, "SIM run"),
        ({"name": "20261117-181032_JAFWAK_line-reg_PARTIAL"}, "PARTIAL run"),
        ({"valid": False}, "not a valid run"),
        ({"sim": True}, "sim = false"),
        ({"rows": [{"vin_v": 1.8}, {"vin_v": 1.9}]}, "vout_v"),
        ({"rows": [{"vin_v": 1.8, "vout_v": ""}, {"vin_v": 1.9, "vout_v": 1.2}]}, "numeric"),
        ({"rows": [{"vin_v": 1.8, "vout_v": 1.2}]}, "at least two"),
    ],
)
def test_unusable_runs_are_refused(tmp_path, kw, message):
    with pytest.raises(mf.ReportInputError, match=message):
        mf.read_run(run_folder(tmp_path, **kw), "line-reg")


def test_a_run_of_another_test_is_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match="'load-reg' run"):
        mf.read_run(run_folder(tmp_path, "load-reg"), "line-reg")


def test_missing_run_files(tmp_path):
    folder = run_folder(tmp_path)
    (folder / "summary.json").unlink()
    with pytest.raises(mf.ReportInputError, match=r"missing summary\.json"):
        mf.read_run(folder, "line-reg")
    with pytest.raises(mf.ReportInputError, match="no run folder"):
        mf.read_run(tmp_path / "gone", "line-reg")


# --- Pairing ---------------------------------------------------------------------------------
def test_sim_at_another_load_is_refused(tmp_path):
    s = spec(tmp_path, measured=run_folder(tmp_path, name="r20", i_load=0.020))
    with pytest.raises(mf.ReportInputError, match=r"sim is at 1 mA but r20 at 20\.00 mA"):
        mf.check_pair(s, mf.read_sim_csv(s.sim), mf.read_run_for(s))


def test_load_reg_sim_must_be_in_amps(tmp_path):
    s = spec(tmp_path, "load-reg", sim=sim_csv(tmp_path, "/vout X,/vout Y\n1,1.2\n20,1.19\n", "ma.csv"))
    with pytest.raises(mf.ReportInputError, match="load current in A"):
        mf.check_pair(s, mf.read_sim_csv(s.sim), mf.read_run_for(s))


# --- Manifest --------------------------------------------------------------------------------
def test_the_committed_manifest_is_valid_and_its_files_exist():
    specs = mf.load_manifest(mf.DEFAULT_MANIFEST)
    assert {s.name for s in specs} >= {"load_reg", "line_reg_1mA", "load_tran", "enable"}
    for s in specs:
        assert s.sim is None or s.sim.is_file(), s.sim  # only iq figures may have no sim yet
        assert s.measured.is_dir(), s.measured
        assert all(r.is_dir() for r in s.measured_rails), s.measured_rails


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        (
            '[[figure]]\nname="a"\nkind="load-reg"\nsim="s"\nmeasured="m"\nzoom_x=[1.7,1.9]\n',
            "line-reg and temp-curve figures only",
        ),
        ('[[figure]]\nname="a"\nkind="line-reg"\nsim="s"\nmeasured="m"\nzoom_x=[1.9,1.7]\n', "low < high"),
        ('[[figure]]\nname="a"\nkind="line-reg"\nsim="s"\nmeasured="m"\ncolour="red"\n', "colour"),
        ('[[figure]]\nname="a"\nkind="bode"\nsim="s"\nmeasured="m"\n', "kind"),
        ('[[figure]]\nname="a b"\nkind="load-reg"\nsim="s"\nmeasured="m"\n', "name"),
        ('[[figure]]\nname="a"\nkind="load-reg"\nsim="s"\nmeasured="m"\n' * 2, "unique"),
        ("figure = [\n", "figures.toml"),
    ],
)
def test_bad_manifest_is_refused(tmp_path, toml, message):
    p = tmp_path / "figures.toml"
    p.write_text(toml)
    with pytest.raises(mf.ReportInputError, match=message):
        mf.load_manifest(p)


def test_manifest_paths_are_relative_to_it(tmp_path):
    p = tmp_path / "figures.toml"
    p.write_text('[[figure]]\nname="a"\nkind="load-reg"\nsim="../s.csv"\nmeasured="runs/r"\n')
    (s,) = mf.load_manifest(p)
    assert s.sim == tmp_path / "../s.csv" and s.measured == tmp_path / "runs/r"


# --- Figures ---------------------------------------------------------------------------------
def _data_lines(ax):
    return {line.get_label(): line for line in ax.get_lines()}


def test_figure_plots_both_curves_as_they_are(tmp_path):
    s = spec(tmp_path)
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
    fig = mf.make_figure(s, sim, run)
    (ax,) = fig.axes
    lines = _data_lines(ax)
    assert np.array_equal(lines["Simulation"].get_ydata(), sim.y)  # no offset, no scaling
    assert np.array_equal(lines["Measured"].get_ydata(), run.vout)
    fig.canvas.draw()
    assert ax.yaxis.get_offset_text().get_text() == ""  # absolute volts, no "+1.19"
    assert ax.get_ylabel() == mf.VOUT_LABEL
    assert "1.0 mA" in fig.get_suptitle()  # the condition from the run's summary
    legend = [t.get_text() for t in ax.get_legend().get_texts()]
    assert legend == ["Simulation", "Measured"]  # the same order on every figure


def test_load_reg_x_axis_in_ma(tmp_path):
    s = spec(tmp_path, "load-reg")
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
    (ax,) = mf.make_figure(s, sim, run).axes
    lines = _data_lines(ax)
    assert np.allclose(lines["Simulation"].get_xdata(), sim.x * 1e3)
    assert np.allclose(lines["Measured"].get_xdata(), run.x * 1e3)
    assert "mA" in ax.get_xlabel()


def test_zoom_panel_shows_only_its_range(tmp_path):
    s = spec(tmp_path, zoom_x=(1.75, 1.9))
    fig = mf.make_figure(s, mf.read_sim_csv(s.sim), mf.read_run_for(s))
    full, zoom = fig.axes
    assert len(_data_lines(full)["Measured"].get_xdata()) == 3
    assert _data_lines(zoom)["Measured"].get_xdata().tolist() == [1.8, 1.9]
    assert zoom.get_xlim() == (1.75, 1.9)
    assert full.get_legend() is not None and zoom.get_legend() is None


def test_zoom_with_no_data_is_refused(tmp_path):
    s = spec(tmp_path, zoom_x=(2.5, 3.0))
    with pytest.raises(mf.ReportInputError, match="holds no"):
        mf.make_figure(s, mf.read_sim_csv(s.sim), mf.read_run_for(s))


def test_vout_range_sets_the_axis_and_never_cuts_data(tmp_path):
    s = spec(tmp_path, vout_range=(1.0, 1.3))
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
    assert mf.make_figure(s, sim, run).axes[0].get_ylim() == (1.0, 1.3)
    narrow = s.model_copy(update={"vout_range": (1.195, 1.3)})  # the run's 1.19 V point is below it
    with pytest.raises(mf.ReportInputError, match="cut off"):
        mf.make_figure(narrow, sim, run)


# --- Command line ----------------------------------------------------------------------------
def _manifest(tmp_path: Path, measured: Path) -> Path:
    sim = sim_csv(tmp_path, LINE_SIM, "line.csv")
    p = tmp_path / "figures.toml"
    p.write_text(
        f'[[figure]]\nname = "line"\nkind = "line-reg"\nsim = "{sim.name}"\nmeasured = "{measured.name}"\n'
    )
    return p


def test_main_writes_pdf_and_png(tmp_path, capsys):
    p = _manifest(tmp_path, run_folder(tmp_path))
    assert mf.main(["--manifest", str(p)]) == 0
    out = tmp_path / "figures"
    assert sorted(f.name for f in out.iterdir()) == ["line.pdf", "line.png"]
    assert (out / "line.pdf").read_bytes().startswith(b"%PDF")
    assert "wrote" in capsys.readouterr().out


def test_pdf_is_reproducible(tmp_path):
    """Same inputs, same bytes: regenerating doesn't show up as a change in git."""
    p = _manifest(tmp_path, run_folder(tmp_path))
    mf.main(["--manifest", str(p), "--out", str(tmp_path / "a")])
    mf.main(["--manifest", str(p), "--out", str(tmp_path / "b")])
    pdf = (tmp_path / "a/line.pdf").read_bytes()
    assert pdf == (tmp_path / "b/line.pdf").read_bytes()
    assert b"/CreationDate" not in pdf  # two runs within a second would match even with a date in it
    assert b"line.csv" in pdf  # the sources are recorded in the PDF's metadata


def test_bad_input_exits_2_and_writes_nothing(tmp_path, capsys):
    p = _manifest(tmp_path, run_folder(tmp_path, valid=False))
    assert mf.main(["--manifest", str(p)]) == 2
    assert "not a valid run" in capsys.readouterr().err
    assert not (tmp_path / "figures").exists()


def test_only_an_unknown_name_exits_2(tmp_path, capsys):
    p = _manifest(tmp_path, run_folder(tmp_path))
    assert mf.main(["--manifest", str(p), "--only", "nope"]) == 2
    assert "no figure named nope" in capsys.readouterr().err


def test_the_committed_figures_build(tmp_path):
    """Every figure in figures.toml builds from the files in the repo (as on a fresh clone)."""
    assert mf.main(["--out", str(tmp_path)]) == 0
    names = {s.name for s in mf.load_manifest(mf.DEFAULT_MANIFEST)}
    summary = mf.read_manifest(mf.DEFAULT_MANIFEST).summary
    if summary is not None:
        names.add(summary.name)
    assert {f.stem for f in tmp_path.glob("*.pdf")} == names


# --- Transients (load-tran, enable-startup) ----------------------------------------------------
def transient_sim(tmp_path: Path, kind: str) -> Path:
    """A sim like Cadence's: sparse where flat, dense at each edge. load-tran: steps at 0.2 s (up)
    and 0.3 s (down); enable-startup: off at 0.2 s, on at 0.3 s (off before 0.1 s too)."""
    t = np.unique(
        np.r_[
            0.0,
            np.linspace(0.05, 0.0501, 10),
            0.1,
            np.linspace(0.2, 0.2001, 50),
            0.25,
            np.linspace(0.3, 0.3001, 50),
            0.4,
        ]
    )
    if kind == "load-tran":
        v = np.full_like(t, 1.205)
        v[(t > 0.2) & (t < 0.2001)] = 1.195  # dip on the step up
        v[(t > 0.3) & (t < 0.3001)] = 1.215  # kick on the step down
        v[t < 0.1] = 0.0  # still off at the start, as in the real export
    else:
        v = np.where((t > 0.2) & (t <= 0.3), 0.0, 1.205)  # off at 0.2 s, on at 0.3 s
        v[(t > 0.3) & (t < 0.30005)] = 0.6  # part way up
    lines = [
        '"/vout (modelFiles=tsmc180.scs:TT,temperature=27) X","/vout (modelFiles=tsmc180.scs:TT,temperature=27) Y"'
    ]
    lines += [f"{a!r},{b!r}" for a, b in zip(t.tolist(), v.tolist(), strict=True)]
    return sim_csv(tmp_path, "\n".join(lines) + "\n", f"{kind}.csv")


def transient_run(tmp_path: Path, kind: str, name: str | None = None) -> Path:
    """A saved load-tran / enable-startup run: summary edges and waveform_<edge>.csv, t = 0 at the trigger."""
    folder = tmp_path / (name or f"20261117-174422_JAFWAK_{kind}")
    folder.mkdir()
    (folder / "meta.json").write_text(json.dumps({"test": kind, "sim": False}))
    t = np.linspace(-20e-6, 100e-6, 121) if kind == "load-tran" else np.linspace(-600e-6, 5000e-6, 5601)
    if kind == "load-tran":
        edges = {"rising": {"i_from": 0.001, "i_to": 0.020}, "falling": {"i_from": 0.020, "i_to": 0.001}}
        waves = {"rising": np.where(t < 0, 1.1945, 1.1906), "falling": np.where(t < 0, 1.1905, 1.1943)}
    else:
        edges = {"rising": {"vout": {}}, "falling": {"vout": {}}}
        waves = {"rising": np.where(t < 0, 0.0, 1.19), "falling": np.where(t < 0, 1.19, 0.0)}
    summary = {"valid": True, "issues": [], "vin": 1.8, "i_load_a": 0.0048, "edges": edges}
    (folder / "summary.json").write_text(json.dumps(summary))
    for edge, v in waves.items():
        rows = ["t_s,vout_v,vout_smoothed_v"] + [
            f"{a!r},{b!r},{b + 1!r}" for a, b in zip(t.tolist(), v.tolist(), strict=True)
        ]
        (folder / f"waveform_{edge}.csv").write_text("\n".join(rows) + "\n")
    return folder


def tspec(tmp_path: Path, kind: str = "load-tran", **kw) -> mf.FigureSpec:
    fields = {
        "name": "tr",
        "kind": kind,
        "sim": transient_sim(tmp_path, kind),
        "measured": transient_run(tmp_path, kind),
        "sim_edges": (0.2, 0.3) if kind == "load-tran" else (0.3, 0.2),
        "window_us": (-10, 100),
    } | kw
    return mf.FigureSpec(**fields)


def _load(s):
    sim, run = mf.read_sim_for(s), mf.read_run_for(s)
    mf.check_pair(s, sim, run)
    return sim, run


def test_load_tran_aligns_each_edge_at_its_step_and_changes_nothing(tmp_path):
    s = tspec(tmp_path, zoom_us=(-1, 6))
    sim, run = _load(s)
    fig = mf.make_figure(s, sim, run)
    assert len(fig.axes) == 4  # 2 edges x (window, zoom)
    up = _data_lines(fig.axes[0])
    st = up["Simulation"].get_xdata()
    assert np.isclose(st, 0).any()  # the 0.2 s step is t = 0
    keep = (sim.x - 0.2) * 1e6
    assert np.array_equal(up["Simulation"].get_ydata(), sim.y[np.isin(keep, st)])  # values untouched
    ((mt, mv),) = run.edges["rising"]  # load-tran saves one capture per edge
    shown = (mt >= -10e-6) & (mt <= 100e-6)  # the window
    assert np.allclose(up["Measured"].get_xdata(), mt[shown] * 1e6)
    assert np.array_equal(up["Measured"].get_ydata(), mv[shown])  # vout_v, not the smoothed column
    assert fig.axes[0].get_title(loc="left") == "(a) Load step up, 1 → 20 mA"
    assert fig.axes[1].get_title(loc="left") == "(b) zoom, \u22121 to 6 µs"
    fig.canvas.draw()
    assert all(ax.yaxis.get_offset_text().get_text() == "" for ax in fig.axes)


def test_sim_line_reaches_the_panel_edge_where_spectre_wrote_no_points(tmp_path):
    s = tspec(tmp_path)
    sim, run = _load(s)
    st = _data_lines(mf.make_figure(s, sim, run).axes[1])["Simulation"].get_xdata()  # the step down
    assert st.min() < -10 and st.max() > 100  # a real sample beyond each end (the axes clip it)


def test_load_step_on_the_ldo_while_off_is_refused(tmp_path):
    s = tspec(tmp_path, sim_edges=(0.05, 0.3))  # VOUT is 0 V at 0.05 s in the sim
    with pytest.raises(mf.ReportInputError, match="not the same state"):
        _load(s)


def test_swapped_load_steps_are_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match="swapped"):
        _load(tspec(tmp_path, sim_edges=(0.3, 0.2)))


def test_enable_figure_with_a_span_per_edge(tmp_path):
    s = tspec(
        tmp_path,
        "enable-startup",
        window_us=(-500, 4500),
        zoom_us={"rising": (-100, 1000), "falling": (-2, 10)},
    )
    sim, run = _load(s)
    fig = mf.make_figure(s, sim, run)
    a, b, c, d = fig.axes
    assert a.get_xlim() == (-0.5, 4.5) and "(ms)" in a.get_xlabel()  # over 2 ms: in ms
    assert b.get_xlim() == (-100, 1000) and "(µs)" in b.get_xlabel()
    assert d.get_xlim() == (-2, 10)
    assert a.get_xlabel() and c.get_xlabel()  # spans differ by row: every panel keeps its label
    assert (
        a.get_title(loc="left") == "(a) Enable on (startup)" and c.get_title(loc="left") == "(c) Enable off"
    )
    assert "4.8 mA" in fig.get_suptitle()


def test_enable_edges_swapped_are_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match=r"not the same state|swapped"):
        _load(tspec(tmp_path, "enable-startup", sim_edges=(0.2, 0.3)))


def test_load_tran_run_without_its_loads_is_refused(tmp_path):
    s = tspec(tmp_path)
    summary = json.loads((s.measured / "summary.json").read_text())
    del summary["edges"]["falling"]["i_to"]
    (s.measured / "summary.json").write_text(json.dumps(summary))
    with pytest.raises(mf.ReportInputError, match="no i_from / i_to"):
        mf.read_run(s.measured, "load-tran")


def test_transient_run_missing_a_waveform_is_refused(tmp_path):
    s = tspec(tmp_path)
    (s.measured / "waveform_falling.csv").unlink()
    with pytest.raises(mf.ReportInputError, match=r"missing waveform_falling\.csv"):
        mf.read_run(s.measured, "load-tran")


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ("", "need sim_edges and window_us"),
        ("sim_edges=[0.2,0.3]\nwindow_us=[10,100]\n", "before the edge"),
        ("sim_edges=[0.2,0.2]\nwindow_us=[-10,100]\n", "two different times"),
        ("sim_edges=[0.2,0.3]\nwindow_us={rising=[-10,100]}\n", "both rising and falling"),
        ("sim_edges=[0.2,0.3]\nwindow_us=[-10,100]\nvout_range=[1,2]\n", "vout_range"),
    ],
)
def test_bad_transient_manifest_is_refused(tmp_path, extra, message):
    p = tmp_path / "figures.toml"
    p.write_text(f'[[figure]]\nname="a"\nkind="load-tran"\nsim="s"\nmeasured="m"\n{extra}')
    with pytest.raises(mf.ReportInputError, match=message):
        mf.load_manifest(p)


def test_transient_keys_on_a_dc_figure_are_refused(tmp_path):
    p = tmp_path / "figures.toml"
    p.write_text('[[figure]]\nname="a"\nkind="load-reg"\nsim="s"\nmeasured="m"\nsim_edges=[0.2,0.3]\n')
    with pytest.raises(mf.ReportInputError, match="transient figures only"):
        mf.load_manifest(p)


def test_header_with_a_list_valued_parameter(tmp_path):
    """Cadence lists several model files in one modelFiles= value, separated by commas."""
    head = "/vout (modelFiles=a.scs:tt,a.scs:tt_m,temperature=27)"
    c = mf.read_sim_csv(sim_csv(tmp_path, f'"{head} X","{head} Y"\n0,1\n1,2\n'))
    assert c.params == {"modelFiles": "a.scs:tt,a.scs:tt_m", "temperature": "27"}


def test_header_parameter_without_a_name_is_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match="name=value"):
        mf.read_sim_csv(
            sim_csv(tmp_path, '"/vout (tt,temperature=27) X","/vout (tt,temperature=27) Y"\n0,1\n1,2\n')
        )


def test_transient_without_zoom_puts_the_edges_side_by_side(tmp_path):
    s = tspec(tmp_path)
    sim, run = _load(s)
    fig = mf.make_figure(s, sim, run)
    a, b = fig.axes
    assert tuple(fig.get_size_inches()) == (mf.WIDTH_IN, mf.HEIGHT_IN)  # as a DC figure
    assert a.get_title(loc="left").startswith("(a) Load step up") and b.get_title(loc="left").startswith(
        "(b) Load step down"
    )
    assert a.get_xlabel() and b.get_xlabel()


def test_line_tran_uses_the_long_capture_where_the_fast_one_is_too_short(tmp_path):
    folder = transient_run(tmp_path, "line-tran")
    summary = json.loads((folder / "summary.json").read_text())
    summary["edges"] = {
        "rising": {"vin_from": 1.75, "vin_to": 1.85},
        "falling": {"vin_from": 1.85, "vin_to": 1.75},
    }
    (folder / "summary.json").write_text(json.dumps(summary))
    for edge, (lo, hi) in {"rising": (1.1888, 1.1933), "falling": (1.1933, 1.1888)}.items():
        t = np.linspace(-1e-3, 19e-3, 2001)
        rows = ["t_s,vout_v"] + [f"{a!r},{(lo if a < 0 else hi)!r}" for a in t.tolist()]
        (folder / f"waveform_long_{edge}.csv").write_text("\n".join(rows) + "\n")
    run = mf.read_run(folder, "line-tran")
    assert len(run.edges["rising"]) == 2
    fast, long = run.edges["rising"]
    s = mf.FigureSpec(
        name="lt",
        kind="line-tran",
        sim=tmp_path / "x.csv",
        measured=folder,
        sim_edges=(0.2, 0.3),
        window_us=(-1000, 5000),
    )
    assert mf.capture_for(s, run, "rising", (-1000, 5000))[0] is long[0]
    assert mf.capture_for(s, run, "rising", (-10, 50))[0] is fast[0]  # the finer one when it covers the span
    with pytest.raises(mf.ReportInputError, match="no measured rising capture covers"):
        mf.capture_for(s, run, "rising", (-2000, 5000))


def test_line_tran_edges_swapped_are_refused():
    """On the committed line_tran pair: VIN up must raise VOUT, so swapped edge times are refused."""
    (s,) = [f for f in mf.load_manifest(mf.DEFAULT_MANIFEST) if f.name == "line_tran"]
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
    mf.check_pair(s, sim, run)
    swapped = s.model_copy(update={"sim_edges": (s.sim_edges[1], s.sim_edges[0])})
    with pytest.raises(mf.ReportInputError, match="swapped"):
        mf.check_pair(swapped, sim, run)


def test_sim_on_its_own_axis_keeps_both_absolute_at_the_same_v_per_div(tmp_path):
    s = tspec(tmp_path, sim_axis="own")
    sim, run = _load(s)
    fig = mf.make_figure(s, sim, run)
    pairs = [
        (ax, ax.get_shared_x_axes().get_siblings(ax))
        for ax in fig.axes
        if ax.get_ylabel().endswith("measured (V)")
    ]
    assert len(pairs) == 2  # one per edge (no zoom: side by side)
    for ax, siblings in pairs:
        (twin,) = [a for a in siblings if a is not ax]
        lo, hi = ax.get_ylim()
        tlo, thi = twin.get_ylim()
        assert thi - tlo == pytest.approx(hi - lo)  # the same V/div
        (meas,) = ax.get_lines()[1:]  # [0] is the t = 0 marker
        (sim_line,) = twin.get_lines()
        assert sim_line.get_label() == "Simulation, right axis"
        d = tlo - lo
        t = sim_line.get_xdata()
        before_sim = sim_line.get_ydata()[t <= 0][-1]
        before_meas = np.mean(meas.get_ydata()[meas.get_xdata() < 0])
        assert d == pytest.approx(before_sim - before_meas)  # offset = the pre-edge difference
        assert any(f"{abs(d) * 1e3:.1f} mV" in txt.get_text() for txt in ax.texts)  # and it is printed
        assert set(np.round(sim_line.get_ydata(), 9)) <= set(np.round(sim.y, 9))  # the CSV's own values


def test_vout_range_with_an_own_axis_is_refused(tmp_path):
    p = tmp_path / "figures.toml"
    p.write_text(
        '[[figure]]\nname="a"\nkind="load-reg"\nsim="s"\nmeasured="m"\nsim_axis="own"\nvout_range=[1,2]\n'
    )
    with pytest.raises(mf.ReportInputError, match="vout_range is for the shared axis"):
        mf.load_manifest(p)


def test_both_writes_the_shared_figure_and_an_own_axis_copy(tmp_path):
    p = tmp_path / "figures.toml"
    p.write_text(
        '[[figure]]\nname="lr"\nkind="line-reg"\nsim="s"\nmeasured="m"\nsim_axis="both"\nvout_range=[0.7,1.3]\n'
    )
    shared, own = mf.load_manifest(p)
    assert (shared.name, shared.sim_axis, shared.vout_range) == ("lr", "shared", (0.7, 1.3))
    assert (own.name, own.sim_axis, own.vout_range) == ("lr_own_axis", "own", None)


def test_both_name_clashing_with_another_figure_is_refused(tmp_path):
    p = tmp_path / "figures.toml"
    fig = '[[figure]]\nname="{}"\nkind="load-reg"\nsim="s"\nmeasured="m"\n{}'
    p.write_text(fig.format("a", 'sim_axis="both"\n') + fig.format("a_own_axis", ""))
    with pytest.raises(mf.ReportInputError, match="unique"):
        mf.load_manifest(p)


def test_dc_own_axis_aligns_on_the_mean_difference_and_keeps_the_values(tmp_path):
    s = spec(tmp_path, sim_axis="own")
    sim, run = mf.read_sim_for(s), mf.read_run_for(s)
    fig = mf.make_figure(s, sim, run)
    ax, twin = fig.axes
    (meas,) = ax.get_lines()
    (sim_line,) = twin.get_lines()
    assert np.array_equal(sim_line.get_ydata(), sim.y) and np.array_equal(meas.get_ydata(), run.vout)
    lo, hi = ax.get_ylim()
    tlo, thi = twin.get_ylim()
    assert thi - tlo == pytest.approx(hi - lo)  # the same V/div
    d = np.mean(np.interp(run.x, sim.x, sim.y) - run.vout)  # all measured points are inside the sim
    assert tlo - lo == pytest.approx(d)
    assert any(f"{abs(d) * 1e3:.1f} mV" in t.get_text() for t in ax.texts)
    assert ax.get_legend() is None and len(fig.legends) == 1  # under the figure


def test_dc_own_axis_with_no_overlap_is_refused(tmp_path):
    far = sim_csv(tmp_path, "/vout X,/vout Y\n2.5,1.2\n2.6,1.21\n", "far.csv")  # VIN beyond the run's
    s = spec(tmp_path, sim=far, sim_axis="own")
    with pytest.raises(mf.ReportInputError, match="no measured point inside"):
        mf.make_figure(s, mf.read_sim_for(s), mf.read_run_for(s))


def test_only_a_both_figures_base_name_selects_both(tmp_path):
    sim = sim_csv(tmp_path, LINE_SIM, "line.csv")
    run = run_folder(tmp_path)
    p = tmp_path / "figures.toml"
    p.write_text(
        f'[[figure]]\nname = "line"\nkind = "line-reg"\nsim = "{sim.name}"\nmeasured = "{run.name}"\nsim_axis = "both"\n'
    )
    assert mf.main(["--manifest", str(p), "--only", "line"]) == 0
    assert sorted(f.name for f in (tmp_path / "figures").glob("*.pdf")) == ["line.pdf", "line_own_axis.pdf"]


# --- Model libraries ----------------------------------------------------------------------------
def test_model_report_groups_the_sims_by_library(tmp_path):
    a = sim_csv(
        tmp_path,
        '"/vout (modelFiles=x.scs:tt,x.scs:tt_m) X","/vout (modelFiles=x.scs:tt,x.scs:tt_m) Y"\n0,1\n1,2\n',
        "a.csv",
    )
    b = sim_csv(
        tmp_path,
        '"/vout (modelFiles=x.scs:tt_m,x.scs:tt) X","/vout (modelFiles=x.scs:tt_m,x.scs:tt) Y"\n0,1\n1,2\n',
        "b.csv",
    )
    c = sim_csv(
        tmp_path, '"/vout (modelFiles=y.scs:TT) X","/vout (modelFiles=y.scs:TT) Y"\n0,1\n1,2\n', "c.csv"
    )
    d = sim_csv(tmp_path, "/vout X,/vout Y\n0,1\n1,2\n", "d.csv")
    specs = {
        n: mf.FigureSpec(name=n, kind="load-reg", sim=p, measured=tmp_path)
        for n, p in zip("abcd", (a, b, c, d), strict=True)
    }
    lines, same = mf.model_report([(specs[n], mf.read_sim_csv(specs[n].sim)) for n in "ab"])
    assert same  # the same files in another order are the same library
    lines, same = mf.model_report([(specs[n], mf.read_sim_csv(specs[n].sim)) for n in "abcd"])
    assert not same
    text = "\n".join(lines)
    assert "x.scs: tt, tt_m" in text and "y.scs: TT" in text and "not recorded" in text
    assert "a.csv, b.csv" in text


def test_same_models_refuses_mixed_libraries_and_writes_nothing(tmp_path, capsys):
    run = run_folder(tmp_path)

    def quoted(models: str) -> str:  # a comma inside a header: Cadence quotes it
        head = f"/vout (iload=0.001,modelFiles={models})"
        return f'"{head} X","{head} Y"\n' + LINE_SIM.split("\n", 1)[1]

    one = sim_csv(tmp_path, quoted("x.scs:tt"), "one.csv")
    two = sim_csv(tmp_path, quoted("y.scs:TT"), "two.csv")
    entry = '[[figure]]\nname = "{}"\nkind = "line-reg"\nsim = "{}"\nmeasured = "' + run.name + '"\n'
    p = tmp_path / "figures.toml"
    p.write_text("same_models = true\n" + entry.format("one", one.name) + entry.format("two", two.name))
    assert mf.main(["--manifest", str(p)]) == 2
    err = capsys.readouterr().err
    assert "same_models" in err and "x.scs: tt" in err and "y.scs: TT" in err
    assert not (tmp_path / "figures").exists()
    p.write_text(entry.format("one", one.name) + entry.format("two", two.name))  # off: drawn, and reported
    assert mf.main(["--manifest", str(p)]) == 0
    assert "sim model libraries:" in capsys.readouterr().out


# --- Several signals per CSV (Cadence's multi-trace export, and cadence/export_sims.ocn) -------
MULTI = '"/vout X","/vout Y","/vin X","/vin Y"\n0,1.2,0,1.75\n1e-06,1.21,1e-06,1.85\n2e-06,1.2,2e-06,1.85\n'


def test_picks_one_signal_from_a_multi_signal_export(tmp_path):
    p = sim_csv(tmp_path, MULTI)
    vout, vin = mf.read_sim_csv(p), mf.read_sim_csv(p, "/vin")  # /vout is the default
    assert vout.signal == "/vout" and vout.y.tolist() == [1.2, 1.21, 1.2]
    assert vin.signal == "/vin" and vin.y.tolist() == [1.75, 1.85, 1.85]
    assert mf.sim_signals(p) == ["/vout", "/vin"]


def test_a_signal_that_isnt_in_the_file_is_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match=r"no signal '/en'.*/vout, /vin"):
        mf.read_sim_csv(sim_csv(tmp_path, MULTI), "/en")


def test_traces_of_different_lengths_leave_blank_cells(tmp_path):
    """Cadence pads a shorter trace with empty cells; those rows belong to the longer one only."""
    text = '"/vout X","/vout Y","/vin X","/vin Y"\n0,1.2,0,1.75\n1,1.21,,\n2,1.2,,\n'
    p = sim_csv(tmp_path, text)
    assert mf.read_sim_csv(p).x.tolist() == [0, 1, 2]
    with pytest.raises(mf.ReportInputError, match="at least two points"):
        mf.read_sim_csv(p, "/vin")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('"/vout X","/vout Y","/vin X"\n0,1,0\n1,2,1\n', "pairs of columns"),
        ('"/vout X","/vin Y"\n0,1\n1,2\n', "different waveforms"),
        ('"/vout X","/vout Y","/vout X","/vout Y"\n0,1,0,1\n1,2,1,2\n', "twice"),
        ('"/vout X","/vout Y"\n0,1\n1,\n', "half a point"),
    ],
)
def test_malformed_multi_signal_export_is_refused(tmp_path, text, message):
    with pytest.raises(mf.ReportInputError, match=message):
        mf.read_sim_csv(sim_csv(tmp_path, text))


def test_figure_uses_its_sim_signal(tmp_path):
    p = sim_csv(tmp_path, MULTI.replace("/vout", "/out"), "m.csv")
    s = spec(tmp_path, sim=p, sim_signal="/out")
    assert mf.read_sim_for(s).signal == "/out"


def test_reads_what_export_sims_ocn_writes(tmp_path):
    """The header and number format cadence/export_sims.ocn writes ("%s X","%s Y" and %.15g)."""
    text = (
        '"/vout X","/vout Y","I:/V0/PLUS X","I:/V0/PLUS Y"\n'
        "0.202,1.20265041234567,0.202,-0.0183\n"
        "0.20200001,1.20265100000001,0.20200001,-0.0183\n"
        "0.20200002,1.2027,0.20200002,-0.0184\n"
    )
    p = sim_csv(tmp_path, text)
    assert mf.sim_signals(p) == ["/vout", "I:/V0/PLUS"]
    assert mf.read_sim_csv(p).y[0] == 1.20265041234567  # full precision kept
    assert mf.read_sim_csv(p, "I:/V0/PLUS").y.tolist() == [-0.0183, -0.0183, -0.0184]


def test_export_script_header_format_matches_the_parser():
    """Guard against the .ocn and the parser drifting apart: "<sig> (modelFiles=...) X", "... Y", %.15g."""
    ocn = (Path(mf.HERE) / "cadence" / "export_sims.ocn").read_text()
    assert r'sprintf(nil "\"%s%s X\",\"%s%s Y\"" s params s params)' in ocn
    assert r'strcat("modelFiles=" buildString(models ","))' in ocn
    assert r'sprintf(nil "%s=%s" sweep text)' in ocn  # a swept parameter, as maestro writes it
    assert r'(numberp(value) sprintf(nil "%g" value))' in ocn  # numbers as %g; strings as they are
    assert "numberp(x) && numberp(y)" in ocn  # a waveform object where a number belongs is refused
    assert '"%.15g,%.15g"' in ocn


def test_reads_the_model_files_export_sims_ocn_records(tmp_path):
    """The header export_sims.ocn writes when it finds the netlist's model includes."""
    head = "/vout (modelFiles=cr018gpii_v1d0.scs:tt,cr018gpii_v1d0.scs:tt_m)"
    p = sim_csv(
        tmp_path,
        f'"{head} X","{head} Y","/vcc (modelFiles=cr018gpii_v1d0.scs:tt,cr018gpii_v1d0.scs:tt_m) X","/vcc (modelFiles=cr018gpii_v1d0.scs:tt,cr018gpii_v1d0.scs:tt_m) Y"\n0,1.2,0,1.8\n1,1.2,1,1.8\n',
    )
    sim = mf.read_sim_csv(p)
    assert mf.sim_models(sim) == frozenset({"cr018gpii_v1d0.scs:tt", "cr018gpii_v1d0.scs:tt_m"})


def test_reads_a_nested_corner_and_iload_sweep_as_export_sims_ocn_writes_it(tmp_path):
    """A swept modelFiles (the corner) outside an iload sweep: the header names both, modelFiles first."""
    head = "/vout (modelFiles=tsmc180.scs:TT,iload=0.0183)"
    p = sim_csv(tmp_path, f'"{head} X","{head} Y"\n0,1.2,\n1,1.2\n'.replace(",\n", "\n"))
    sim = mf.read_sim_csv(p)
    assert sim.params == {"modelFiles": "tsmc180.scs:TT", "iload": "0.0183"}
    assert mf.sim_models(sim) == frozenset({"tsmc180.scs:TT"})


# --- VOUT against temperature (temp-curve) ------------------------------------------------------
TEMP_SIM = '"vout_vs_temp (temperature=27) X","vout_vs_temp (temperature=27) Y"\n-25,1.2075\n25,1.2051\n75,1.2015\n125,1.1970\n'


def temp_run(tmp_path: Path, name: str = "20261121-200121_JAFWAK_temp-curve") -> Path:
    """A saved temp-curve run: curve.csv (one row per temperature bin) and the settings in meta.json."""
    folder = tmp_path / name
    folder.mkdir()
    (folder / "meta.json").write_text(
        json.dumps({"test": "temp-curve", "sim": False, "curve_settings": {"vin": 1.8}})
    )
    (folder / "summary.json").write_text(json.dumps({"valid": True, "issues": []}))
    rows = ["bin_c,temp_c,vref_v,vout_v,n"] + [
        f"{b},{b + 0.1},{1.196 + b * 1e-5},{1.1961 + b * 2e-5},10" for b in (40.0, 13.0, 25.0, 60.0)
    ]
    (folder / "curve.csv").write_text("\n".join(rows) + "\n")
    return folder


def temp_spec(tmp_path: Path, **kw) -> mf.FigureSpec:
    fields = {
        "name": "temp",
        "kind": "temp-curve",
        "sim": sim_csv(tmp_path, TEMP_SIM, "temp.csv"),
        "sim_signal": "vout_vs_temp",
        "measured": temp_run(tmp_path),
    } | kw
    return mf.FigureSpec(**fields)


def test_temp_curve_plots_vout_against_the_measured_temperature(tmp_path):
    s = temp_spec(tmp_path, zoom_x=(10, 65))
    sim, run = mf.read_sim_for(s), mf.read_run_for(s)
    mf.check_pair(s, sim, run)
    assert run.x.tolist() == [13.1, 25.1, 40.1, 60.1]  # temp_c (the bin's mean), sorted
    fig = mf.make_figure(s, sim, run)
    full, zoom = fig.axes
    lines = _data_lines(full)
    assert np.array_equal(lines["Simulation"].get_ydata(), sim.y)
    assert np.array_equal(lines["Measured"].get_ydata(), run.vout)  # curve.csv's vout_v, untouched
    assert full.get_xlabel() == "Temperature (°C)"
    assert (
        full.get_title(loc="left") == "(a) Simulated range"
        and zoom.get_title(loc="left") == "(b) Measured range"
    )
    assert zoom.get_xlim() == (10, 65)
    assert "1.80 V" in fig.get_suptitle()  # VIN from the run's curve settings
    assert full.get_legend() is None and len(fig.legends) == 1  # under the figure, clear of the data


def test_temp_sim_must_be_in_celsius(tmp_path):
    kelvin = '"vout_vs_temp X","vout_vs_temp Y"\n248.15,1.2075\n298.15,1.2051\n398.15,1.1970\n'  # K, not °C
    s = temp_spec(tmp_path, sim=sim_csv(tmp_path, kelvin, "k.csv"))
    with pytest.raises(mf.ReportInputError, match="°C"):
        mf.check_pair(s, mf.read_sim_for(s), mf.read_run_for(s))


def test_temp_run_without_its_curve_is_refused(tmp_path):
    folder = temp_run(tmp_path)
    (folder / "curve.csv").unlink()
    with pytest.raises(mf.ReportInputError, match=r"missing curve\.csv"):
        mf.read_run(folder, "temp-curve")


def test_own_axis_uses_one_offset_per_edge_in_every_panel(tmp_path):
    s = tspec(tmp_path, zoom_us=(-1, 6), sim_axis="own")
    # a measured pre-edge that ramps 10 mV over 20 µs: its mean over -10..0 µs and over -1..0 µs
    # differ by about 2 mV, so a per-panel offset would print two values
    path = s.measured / "waveform_rising.csv"
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        t = float(r["t_s"])
        if t < 0:
            r["vout_v"] = repr(1.1945 + 0.010 * t / 20e-6)
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    sim, run = _load(s)
    fig = mf.make_figure(s, sim, run)
    texts = [[t.get_text() for t in ax.texts] for ax in fig.axes if ax.get_ylabel().endswith("measured (V)")]
    assert len(texts) == 4
    assert texts[0] == texts[1] and texts[2] == texts[3]  # window and zoom of an edge: the same d


def _label_hits(fig) -> list[str]:
    """Labels ('right axis ... mV') whose box touches a drawn curve: the sim's line (sampled densely
    between its points, as it is drawn) or the measured points, in display coordinates."""
    fig.canvas.draw()
    hits = []
    for ax in fig.axes:
        for text in ax.texts:
            box = text.get_window_extent().expanded(1.05, 1.2)
            curves = [line for a in fig.axes if a.bbox.bounds == ax.bbox.bounds for line in a.get_lines()]
            for line in curves:
                x, y = np.asarray(line.get_xdata(), float), np.asarray(line.get_ydata(), float)
                if len(x) < 2 or line.get_label().startswith("_"):  # "_...": the t = 0 marker
                    continue
                if line.get_linestyle() not in ("None", ""):  # a line: every point along it
                    t = np.linspace(0, len(x) - 1, 50 * len(x))
                    x, y = np.interp(t, np.arange(len(x)), x), np.interp(t, np.arange(len(x)), y)
                pts = line.get_transform().transform(np.c_[x, y])
                inside = pts[:, 0] > ax.bbox.x0
                inside &= pts[:, 0] < ax.bbox.x1
                px, py = pts[inside, 0], pts[inside, 1]
                if np.any((px >= box.x0) & (px <= box.x1) & (py >= box.y0) & (py <= box.y1)):
                    hits.append(f"{ax.get_title(loc='left')}: {text.get_text()!r} on {line.get_label()}")
    return hits


def test_own_axis_labels_stay_off_the_curves_on_the_committed_figures():
    for s in mf.load_manifest(mf.DEFAULT_MANIFEST):
        if s.sim_axis != "own":
            continue
        sim, run = mf.read_sim_for(s), mf.read_run_for(s)
        fig = mf.make_figure(s, sim, run)
        assert not _label_hits(fig), (s.name, _label_hits(fig))


def test_reads_a_swept_member_as_export_sims_ocn_writes_it(tmp_path):
    """One member of a maestro sweep: the swept parameter, then the model files (a list value)."""
    head = "/vout (iload=0.001,modelFiles=cr018gpii_v1d0.scs:tt,cr018gpii_v1d0.scs:tt_m)"
    p = sim_csv(tmp_path, f'"{head} X","{head} Y"\n1.7,1.199\n1.8,1.2038\n1.9,1.2085\n')
    sim = mf.read_sim_csv(p)
    assert sim.params["iload"] == "0.001"
    assert mf.sim_models(sim) == frozenset({"cr018gpii_v1d0.scs:tt", "cr018gpii_v1d0.scs:tt_m"})
    s = spec(tmp_path, sim=p)  # the line-reg load check uses iload against the run's 1 mA
    mf.check_pair(s, sim, mf.read_run_for(s))


# --- VREF against temperature, and the line-tran load check ------------------------------------
def test_temp_curve_can_compare_vref_with_the_dmm_reading(tmp_path):
    head = "/vref (iload=0.001)"
    sim_file = sim_csv(
        tmp_path, f'"{head} X","{head} Y"\n-25,1.2072\n25,1.2050\n75,1.2010\n125,1.1965\n', "vref.csv"
    )
    s = temp_spec(tmp_path, sim=sim_file, sim_signal="/vref", measured_signal="vref")
    sim, run = mf.read_sim_for(s), mf.read_run_for(s)
    with (s.measured / "curve.csv").open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    by_t = {float(r["temp_c"]): float(r["vref_v"]) for r in rows}
    assert run.vout.tolist() == [by_t[t] for t in run.x.tolist()]  # vref_v, not vout_v
    fig = mf.make_figure(s, sim, run)
    assert all("V_{REF}" in ax.get_ylabel() for ax in fig.axes)
    assert not any("V_{OUT}" in ax.get_ylabel() for ax in fig.axes)


def test_vref_is_for_temp_curve_figures_only(tmp_path):
    p = tmp_path / "figures.toml"
    p.write_text('[[figure]]\nname="a"\nkind="load-reg"\nsim="s"\nmeasured="m"\nmeasured_signal="vref"\n')
    with pytest.raises(mf.ReportInputError, match="temp-curve"):
        mf.load_manifest(p)


def test_line_tran_sim_at_another_load_is_refused(tmp_path):
    folder = transient_run(tmp_path, "line-tran")
    summary = json.loads((folder / "summary.json").read_text())
    summary["i_load_a"] = 0.0183
    summary["edges"] = {
        "rising": {"vin_from": 1.75, "vin_to": 1.85},
        "falling": {"vin_from": 1.85, "vin_to": 1.75},
    }
    (folder / "summary.json").write_text(json.dumps(summary))
    tm = np.linspace(-20e-6, 100e-6, 121)  # VOUT steps up on VIN up, down on VIN down
    for edge, (lo, hi) in {"rising": (1.1888, 1.1933), "falling": (1.1933, 1.1888)}.items():
        rows = ["t_s,vout_v"] + [f"{a!r},{(lo if a < 0 else hi)!r}" for a in tm.tolist()]
        (folder / f"waveform_{edge}.csv").write_text("\n".join(rows) + "\n")
    s = mf.FigureSpec(
        name="lt",
        kind="line-tran",
        sim=tmp_path / "x.csv",
        measured=folder,
        sim_edges=(0.2, 0.3),
        window_us=(-10, 100),
    )
    run = mf.read_run_for(s)
    t = np.array([0.0, 0.1, 0.2, 0.2001, 0.3, 0.3001, 0.4])
    for iload, ok in (("0.0183", True), ("0.001", False)):
        sim = mf.SimCurve("/vout", {"iload": iload}, t, np.where((t > 0.2) & (t <= 0.3), 1.1933, 1.1888))
        if ok:
            mf.check_pair(s, sim, run)
        else:
            with pytest.raises(mf.ReportInputError, match="sim is at 1 mA but"):
                mf.check_pair(s, sim, run)


def test_every_own_axis_figure_has_a_shared_twin_with_the_same_settings():
    """The two versions of a figure differ only in the axis: same data, spans, labels, title."""
    specs = {s.name: s for s in mf.load_manifest(mf.DEFAULT_MANIFEST)}
    own = [s for s in specs.values() if s.sim_axis == "own"]
    assert own
    for s in own:
        shared = specs.get(s.name.removesuffix(mf.OWN_AXIS_SUFFIX))
        assert shared is not None and shared.sim_axis == "shared", s.name
        skip = {"name", "sim_axis", "vout_range"}
        assert s.model_dump(exclude=skip) == shared.model_dump(exclude=skip), s.name


# --- PSRR ----------------------------------------------------------------------------------------
PSRR_SIM = (
    '"PSRR:/vcc:/vout (iload=0.001,modelFiles=tsmc180.scs:TT) X",'
    '"PSRR:/vcc:/vout (iload=0.001,modelFiles=tsmc180.scs:TT) Y"\n'
    "10,26.6\n100,27.7\n1000,40.1\n10000,55.0\n100000,52.2\n1000000,50.3\n"
)


def psrr_run(tmp_path: Path, rows: list[tuple] | None = None, i_load: float = 0.001) -> Path:
    """A saved psrr run: data.csv with frequency_hz, psrr_db, floor_limited (as the bench writes them)."""
    folder = tmp_path / "20261120-143925_JAFWAK_psrr"
    folder.mkdir()
    (folder / "meta.json").write_text(json.dumps({"test": "psrr", "sim": False}))
    summary = {"valid": True, "issues": [], "vin_dc_v": 1.8, "i_load_a": i_load, "amplitude_v": 0.05}
    (folder / "summary.json").write_text(json.dumps(summary))
    rows = rows or [
        (1000.0, 41.0, "False"),
        (100.0, 26.8, "False"),
        (1e5, 59.0, "True"),
        (1e4, 53.9, "False"),
    ]
    lines = ["frequency_hz,psrr_db,floor_limited,valid"] + [f"{f},{d},{fl},True" for f, d, fl in rows]
    (folder / "data.csv").write_text("\n".join(lines) + "\n")
    return folder


def psrr_spec(tmp_path: Path, **kw) -> mf.FigureSpec:
    fields = {
        "name": "psrr",
        "kind": "psrr",
        "title": "PSRR",
        "sim": sim_csv(tmp_path, PSRR_SIM, "psrr.csv"),
        "sim_signal": "PSRR:/vcc:/vout",
        "measured": psrr_run(tmp_path),
    } | kw
    return mf.FigureSpec(**fields)


def test_psrr_run_is_read_sorted_with_its_floor_flags(tmp_path):
    run = mf.read_run(psrr_run(tmp_path), "psrr")
    assert run.x.tolist() == [100.0, 1000.0, 1e4, 1e5]
    assert run.vout.tolist() == [26.8, 41.0, 53.9, 59.0]  # psrr_db, each with its frequency
    assert run.floor_limited.tolist() == [False, False, False, True]


def test_psrr_run_with_an_unreadable_floor_flag_is_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match="floor_limited"):
        mf.read_run(psrr_run(tmp_path, rows=[(100.0, 26.8, ""), (1e3, 41.0, "False")]), "psrr")


def test_psrr_figure_is_log_frequency_with_floor_points_hollow(tmp_path):
    s = psrr_spec(tmp_path)
    sim, run = _load(s)
    fig = mf.make_figure(s, sim, run)
    (ax,) = fig.axes
    assert ax.get_xscale() == "log" and ax.get_ylabel() == "PSRR (dB)"
    lines = {line.get_label(): line for line in ax.get_lines()}
    assert lines["Simulation"].get_ydata().tolist() == sim.y.tolist()  # plotted as exported
    solid, hollow = lines["Measured"], lines["Measured, at the meter floor (a lower bound)"]
    assert solid.get_xdata().tolist() == [100.0, 1000.0, 1e4] and hollow.get_xdata().tolist() == [1e5]
    assert hollow.get_markerfacecolor() == "white"
    assert "50 mV ripple" in fig.get_suptitle() and "1.0 mA" in fig.get_suptitle()


def test_psrr_sim_that_isnt_in_db_is_refused(tmp_path):
    ratio = PSRR_SIM.replace("55.0", "562.3")  # |vcc/vout|, not dB20 of it
    with pytest.raises(mf.ReportInputError, match="PSRR in dB"):
        _load(psrr_spec(tmp_path, sim=sim_csv(tmp_path, ratio, "ratio.csv")))


def test_psrr_sim_at_another_load_is_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match="the sim is at 1 mA"):
        (tmp_path / "other").mkdir()
        _load(psrr_spec(tmp_path, measured=psrr_run(tmp_path / "other", i_load=0.02)))


@pytest.mark.parametrize("kw", [{"sim_axis": "own"}, {"sim_axis": "both"}, {"vout_range": (0, 70)}])
def test_psrr_options_that_dont_apply_are_refused(tmp_path, kw):
    with pytest.raises(ValueError, match="psrr"):
        psrr_spec(tmp_path, **kw)


# --- Input current on the enable edges -----------------------------------------------------------
def iin_sim(tmp_path: Path) -> Path:
    """The supply current (A) as export_sims.ocn writes "-I:/V0/PLUS": EN off at 0.2 s, on at 0.3 s,
    an inrush peak while VOUT charges, 5 mA with the load on."""
    t = np.unique(np.r_[0.0, 0.1, np.linspace(0.2, 0.2001, 20), 0.25, np.linspace(0.3, 0.3001, 20), 0.4])
    i = np.where((t > 0.2) & (t <= 0.3), 30e-6, 5e-3)
    i[(t > 0.3) & (t < 0.30005)] = 25e-3
    head = '"-I:/V0/PLUS (modelFiles=tsmc180.scs:TT) X","-I:/V0/PLUS (modelFiles=tsmc180.scs:TT) Y"'
    rows = [head] + [f"{a!r},{b!r}" for a, b in zip(t.tolist(), i.tolist(), strict=True)]
    return sim_csv(tmp_path, "\n".join(rows) + "\n", "en_iin.csv")


def iin_run(tmp_path: Path) -> Path:
    """An enable-startup run with its input-current captures, waveform_<edge>_iin.csv."""
    folder = transient_run(tmp_path, "enable-startup")
    t = np.linspace(-600e-6, 5000e-6, 561)
    waves = {"rising": np.where(t < 0, 0.0, 5.5e-3), "falling": np.where(t < 0, 5.5e-3, 0.0)}
    for edge, i in waves.items():
        rows = ["t_s,ina_v,inb_v,iin_a"] + [
            f"{a!r},1.8,1.8,{b!r}" for a, b in zip(t.tolist(), i.tolist(), strict=True)
        ]
        (folder / f"waveform_{edge}_iin.csv").write_text("\n".join(rows) + "\n")
    return folder


def iin_spec(tmp_path: Path, **kw) -> mf.FigureSpec:
    fields = {
        "name": "en_iin",
        "kind": "enable-startup",
        "sim": iin_sim(tmp_path),
        "sim_signal": "-I:/V0/PLUS",
        "measured_signal": "iin",
        "measured": iin_run(tmp_path),
        "sim_edges": (0.3, 0.2),
        "window_us": (-100, 1000),
    } | kw
    return mf.FigureSpec(**fields)


def test_enable_input_current_is_read_from_the_iin_captures_and_drawn_in_ma(tmp_path):
    s = iin_spec(tmp_path)
    sim, run = _load(s)
    t, i = run.edges["rising"][0]
    assert len(t) == 561 and i.max() == pytest.approx(5.5e-3)  # iin_a, not vout_v
    fig = mf.make_figure(s, sim, run)
    a, _ = fig.axes
    assert a.get_ylabel() == "$I_{IN}$ (mA)"
    measured = next(line for line in a.get_lines() if line.get_label() == "Measured")
    assert max(measured.get_ydata()) == pytest.approx(5.5)  # A -> mA, nothing else
    simline = next(line for line in a.get_lines() if line.get_label() == "Simulation")
    assert max(simline.get_ydata()) == pytest.approx(25.0)


def test_enable_input_current_without_its_captures_is_refused(tmp_path):
    s = iin_spec(tmp_path)
    (s.measured / "waveform_falling_iin.csv").unlink()
    with pytest.raises(mf.ReportInputError, match=r"waveform_falling_iin\.csv"):
        mf.read_run_for(s)


def test_enable_input_current_edges_swapped_are_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match=r"IIN .*(not the same state|swapped)|swapped"):
        _load(iin_spec(tmp_path, sim_edges=(0.2, 0.3)))


@pytest.mark.parametrize(
    ("kw", "message"),
    [({"sim_axis": "own"}, "shared axis"), ({"sim_axis": "both"}, "shared axis")],
)
def test_input_current_options_that_dont_apply_are_refused(tmp_path, kw, message):
    with pytest.raises(ValueError, match=message):
        iin_spec(tmp_path, **kw)


def test_iin_is_for_enable_figures_only(tmp_path):
    with pytest.raises(ValueError, match="enable-startup figures only"):
        spec(tmp_path, measured_signal="iin")


# --- Summary table -------------------------------------------------------------------------------
def test_crossing_interpolates_between_the_samples_around_the_level():
    t, y = np.array([0.0, 1.0, 2.0, 3.0]), np.array([0.0, 0.0, 1.0, 1.0])
    assert mf.crossing(t, y, 0.25, rising=True) == pytest.approx(1.25)
    assert mf.crossing(t, 1 - y, 0.25, rising=False) == pytest.approx(1.75)
    assert mf.crossing(t, y, 2.0, rising=True) is None


def _enable_pair():
    """A sim and a run with known edge times: sim EN off at 0.2 s (VOUT to 10 % at +0.9 ms), on at
    0.3 s (to 99 % at +3.96 ms); measured on: 99 % at 5.96 ms, off: 10 % at 1.8 ms."""
    t = np.array([0.0, 0.1, 0.2, 0.201, 0.3, 0.302, 0.304, 0.4])
    v = np.array([1.2, 1.2, 1.2, 0.0, 0.0, 0.6, 1.2, 1.2])
    sim = mf.SimCurve("/vout", {}, t, v)
    mt = np.linspace(-1e-3, 10e-3, 1101)
    rising = 1.19 * np.clip((mt - 2e-3) / 4e-3, 0, 1)
    falling = np.where(mt < 0, 1.19, 1.19 * np.clip(1 - mt / 2e-3, 0, 1))
    run = mf.MeasuredRun(
        Path("run"),
        "enable-startup",
        {},
        np.array([]),
        np.array([]),
        edges={"rising": [(mt, rising)], "falling": [(mt, falling)]},
    )
    s = mf.FigureSpec(
        name="en",
        kind="enable-startup",
        sim=Path("s.csv"),
        measured=Path("run"),
        sim_edges=(0.3, 0.2),
        window_us=(-100, 1000),
    )
    return s, sim, run


def test_enable_metrics_use_the_same_rule_on_both_sides():
    s, sim, run = _enable_pair()
    delay, startup, shutdown, vout = mf.enable_metrics(s, sim, run)
    assert delay.sim.number == pytest.approx(0.4) and delay.measured.number == pytest.approx(2.4)
    assert startup.sim.number == pytest.approx(3.96) and startup.measured.number == pytest.approx(5.96)
    assert shutdown.sim.number == pytest.approx(0.9) and shutdown.measured.number == pytest.approx(1.8)
    assert vout.sim.number == pytest.approx(1.2) and vout.measured.number == pytest.approx(1.19)
    assert startup.measured.bound == ""


def test_a_start_up_longer_than_the_capture_is_a_bound_not_a_number():
    s, sim, run = _enable_pair()
    mt, mv = run.edges["rising"][0]
    short = mt < 4e-3  # ends before VOUT reaches 99 %
    run = mf.MeasuredRun(
        run.folder,
        run.test,
        {},
        run.x,
        run.vout,
        edges={"rising": [(mt[short], mv[short])], "falling": run.edges["falling"]},
    )
    startup = mf.enable_metrics(s, sim, run)[1]
    assert startup.measured.bound == ">" and startup.measured.number == pytest.approx(mt[short][-1] * 1e3)
    assert startup.measured.text("{:.2f}").startswith("> ")


def test_dropout_is_vin_minus_vout_where_vout_is_1_percent_low():
    vin = np.round(np.arange(1.20, 1.901, 0.05), 3)
    vout = np.minimum(1.2, vin - 0.3)
    d = mf.dropout(vin, vout)
    assert d.bound == "" and d.number == pytest.approx(300.0)  # VIN 1.488 V, VOUT 1.188 V
    high = vin >= 1.6  # the sweep stops before VOUT drops: only an upper bound
    d = mf.dropout(vin[high], vout[high])
    assert d.bound == "<" and d.number == pytest.approx((1.6 - 1.188) * 1e3)
    with pytest.raises(mf.ReportInputError, match=r"1\.8 V"):
        mf.dropout(vin[vin < 1.7], vout[vin < 1.7])


def test_psrr_at_interpolates_in_log_frequency_and_keeps_floor_bounds():
    f, db = np.array([100.0, 1e3, 1e4]), np.array([20.0, 40.0, 60.0])
    floor = np.array([False, False, True])
    assert mf.psrr_at(f, db, 10**2.5).number == pytest.approx(30.0)
    assert mf.psrr_at(f, db, 1e3, floor) == mf.Value(40.0)  # an exact point, not at the floor
    assert mf.psrr_at(f, db, 5e3, floor).bound == ">="  # between a real point and a floor one
    assert mf.psrr_at(f, db, 1e6).number is None  # outside the data: nothing made up


def _summary_manifest(tmp_path: Path, summary: str) -> Path:
    line = sim_csv(tmp_path, LINE_SIM, "line.csv")
    measured = run_folder(
        tmp_path,
        rows=[{"vin_v": v, "vout_v": min(1.2, v - 0.3)} for v in np.round(np.arange(1.2, 1.901, 0.05), 3)],
    )
    psrr = psrr_spec(tmp_path)
    p = tmp_path / "figures.toml"
    p.write_text(
        f'[[figure]]\nname = "line"\nkind = "line-reg"\nsim = "{line.name}"\nmeasured = "{measured.name}"\n'
        f'[[figure]]\nname = "psrr"\nkind = "psrr"\nsim = "{psrr.sim.name}"\nsim_signal = "PSRR:/vcc:/vout"\n'
        f'measured = "{psrr.measured.name}"\n' + summary
    )
    return p


def test_main_writes_the_summary_table(tmp_path):
    p = _summary_manifest(
        tmp_path, '[summary]\nline_reg = "line"\npsrr = "psrr"\npsrr_freqs_hz = [1e4, 1e5, 1e7]\n'
    )
    assert mf.main(["--manifest", str(p)]) == 0
    out = tmp_path / "figures"
    assert {"summary.csv", "summary.pdf", "summary.png"} <= {f.name for f in out.iterdir()}
    with (out / "summary.csv").open(encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    assert rows[0] == ["metric", "unit", "Simulation", "Measured"]
    by = {r[0]: r[2:] for r in rows[1:]}
    assert by["PSRR @ 10 kHz"] == ["55.0", "53.9"]
    assert by["PSRR @ 100 kHz"] == ["52.2", "≥ 59.0"]  # measured at the floor: a lower bound
    assert by["PSRR @ 10 MHz"] == ["n/a", "n/a"]  # past both sweeps
    assert by["Dropout @ 1 mA (VOUT 1 % low)"][1] == "300"


def test_only_the_summary_draws_it_and_the_figures_it_reads(tmp_path):
    p = _summary_manifest(tmp_path, '[summary]\npsrr = "psrr"\n')
    assert mf.main(["--manifest", str(p), "--only", "summary"]) == 0
    assert {f.stem for f in (tmp_path / "figures").glob("*.pdf")} == {"summary", "psrr"}
    assert mf.main(["--manifest", str(p), "--only", "line", "--out", str(tmp_path / "b")]) == 0
    assert {f.stem for f in (tmp_path / "b").glob("*.pdf")} == {"line"}  # not asked for: no table


@pytest.mark.parametrize(
    ("summary", "message"),
    [
        ('[summary]\npsrr = "nope"\n', "isn't in the manifest"),
        ('[summary]\nenable = "line"\n', "enable-startup figure"),
        ("[summary]\n", "at least one"),
        ('[summary]\nname = "line"\nline_reg = "line"\n', "also a figure's name"),
        ('[summary]\npsrr = "psrr"\npsrr_freqs_hz = [0]\n', "> 0 Hz"),
    ],
)
def test_bad_summary_is_refused(tmp_path, capsys, summary, message):
    p = _summary_manifest(tmp_path, summary)
    assert mf.main(["--manifest", str(p)]) == 2
    assert message in capsys.readouterr().err


def test_export_script_writes_the_signal_forms_the_new_figures_read():
    """psrr reads "PSRR:<in>:<out>" (dB20 of in / out) and the input-current figure "-I:<terminal>"."""
    ocn = (Path(mf.HERE) / "cadence" / "export_sims.ocn").read_text()
    assert 'rexMatchp("^PSRR:" signal)' in ocn and "dB20(v(car(parts)) / v(cadr(parts)))" in ocn
    assert 'rexMatchp("^-I:" signal)' in ocn


# --- dropout marker on line-reg figures --------------------------------------------------------
KNEE_VIN = np.round(np.arange(1.20, 1.901, 0.05), 3)


def _knee_spec(tmp_path: Path, **kw) -> mf.FigureSpec:
    """A line-reg pair with a knee on both sides: sim VOUT = min(1.2, VIN - 0.25), run VIN - 0.3."""
    sim_rows = "\n".join(f"{v},{min(1.2, v - 0.25)}" for v in KNEE_VIN)
    sim = sim_csv(tmp_path, "/vout (iload=0.001) X,/vout (iload=0.001) Y\n" + sim_rows + "\n", "knee.csv")
    run = run_folder(tmp_path, rows=[{"vin_v": v, "vout_v": min(1.2, v - 0.3)} for v in KNEE_VIN[::-1]])
    return mf.FigureSpec(name="fig", kind="line-reg", title="T", sim=sim, measured=run, **kw)


def test_dropout_point_is_where_dropout_measures():
    vout = np.minimum(1.2, KNEE_VIN - 0.3)
    vin_d, vout_d = mf.dropout_point(KNEE_VIN, vout)
    assert vout_d == pytest.approx(0.99 * 1.2)
    assert (vin_d - vout_d) * 1e3 == pytest.approx(mf.dropout(KNEE_VIN, vout).number)
    high = KNEE_VIN >= 1.6
    assert mf.dropout_point(KNEE_VIN[high], vout[high]) is None  # never reached: no point to mark


def _dropout_marks(ax) -> dict[str, tuple[float, float]]:
    return {
        line.get_label(): (float(line.get_xdata()[0]), float(line.get_ydata()[0]))
        for line in ax.get_lines()
        if line.get_label().startswith("_dropout")
    }


def test_line_reg_figure_marks_the_dropout_of_both_curves(tmp_path):
    s = _knee_spec(tmp_path)
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
    fig = mf.make_figure(s, sim, run)
    (ax,) = fig.axes
    marks = _dropout_marks(ax)
    assert marks["_dropout sim"] == pytest.approx(mf.dropout_point(sim.x, sim.y))
    assert marks["_dropout measured"] == pytest.approx(mf.dropout_point(run.x, run.vout))
    texts = [t.get_text() for t in ax.texts]
    assert f"dropout {mf.dropout(sim.x, sim.y).number:.0f} mV" in texts
    assert f"dropout {mf.dropout(run.x, run.vout).number:.0f} mV" in texts
    legend = [t.get_text() for t in ax.get_legend().get_texts()]
    assert legend == ["Simulation", "Measured"]  # the marks stay out of the legend


def test_dropout_marker_sits_on_the_sim_line_on_its_own_axis(tmp_path):
    s = _knee_spec(tmp_path, sim_axis="own")
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
    fig = mf.make_figure(s, sim, run)
    ax = fig.axes[0]
    twin = next(a for a in fig.axes if a is not ax)
    fig.canvas.draw()
    vin_d, vout_d = mf.dropout_point(sim.x, sim.y)
    x, y = _dropout_marks(ax)["_dropout sim"]
    assert x == pytest.approx(vin_d)
    # drawn on the left axis, at the height the right axis shows vout_d
    shown = twin.transData.inverted().transform(ax.transData.transform((x, y)))[1]
    assert shown == pytest.approx(vout_d, abs=1e-6)


def test_zoom_panel_without_the_dropout_point_has_no_mark(tmp_path):
    s = _knee_spec(tmp_path, zoom_x=[1.7, 1.9])
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
    fig = mf.make_figure(s, sim, run)
    assert _dropout_marks(fig.axes[0]) and not _dropout_marks(fig.axes[1])


def test_summary_takes_one_or_several_line_reg_figures(tmp_path):
    (tmp_path / "a").mkdir(), (tmp_path / "b").mkdir()
    one = _summary_manifest(tmp_path / "a", '[summary]\nline_reg = "line"\n')
    assert mf.read_manifest(one).summary.line_regs() == ["line"]
    two = _summary_manifest(tmp_path / "b", '[summary]\nline_reg = ["line", "line"]\n')
    assert mf.read_manifest(two).summary.line_regs() == ["line", "line"]
    assert mf.main(["--manifest", str(two)]) == 0
    with (tmp_path / "b" / "figures" / "summary.csv").open(encoding="utf-8") as fh:
        rows = [r for r in csv.reader(fh) if r[0].startswith("Dropout")]
    assert len(rows) == 2  # one row per line-reg figure, in the order given


# --- enable-sine: comparator thresholds, sim vs bench -----------------------------------------
SINE_F = 1e3


def _schmitt_wave(t, vt_hi=0.80, vt_lo=0.79, chatter=0, vdd=1.8):
    """EN_AIN: a 0-1.8 V sine starting at 0 V; EN_OUT: a Schmitt output, with `chatter` extra
    output toggles (pairs) right after each falling switch."""
    ain = 0.9 - 0.9 * np.cos(2 * np.pi * SINE_F * t)
    out, state = np.zeros_like(t), False
    for k, a in enumerate(ain):
        if not state and a >= vt_hi:
            state = True
        elif state and a <= vt_lo:
            state = False
        out[k] = vdd if state else 0.0
    if chatter:
        falls = np.nonzero(np.diff(out) < 0)[0]
        for f in falls:
            for j in range(chatter):
                out[f + 3 + 4 * j : f + 5 + 4 * j] = vdd  # brief highs: a rise and a fall each
    return ain, out


def _sine_sim(tmp_path: Path, chatter=0, name="sine.csv", **kw) -> Path:
    t = np.linspace(0, 3e-3, 300001)
    ain, out = _schmitt_wave(t, chatter=chatter, **kw)
    head = '"/en_analog (modelFiles=tsmc180.scs:TT) X","/en_analog (modelFiles=tsmc180.scs:TT) Y",'
    head += '"/en (modelFiles=tsmc180.scs:TT) X","/en (modelFiles=tsmc180.scs:TT) Y"'
    rows = "\n".join(f"{a:.9g},{b:.9g},{a:.9g},{c:.9g}" for a, b, c in zip(t, ain, out, strict=True))
    return sim_csv(tmp_path, head + "\n" + rows + "\n", name)


def _sine_run(
    tmp_path: Path,
    *,
    shape="sine",
    output="en_out",
    vt=(0.845, 0.831),
    summary_vt=None,
    frequency=SINE_F,
    name="20261204-115118_JAFWAK_enable-sine",
) -> Path:
    folder = tmp_path / name
    folder.mkdir()
    (folder / "meta.json").write_text(json.dumps({"test": "enable-sine", "sim": False}))
    fs = 2.0408e6
    t = -0.389e-3 + np.arange(8192) / fs
    ain, out = _schmitt_wave(t, vt_hi=vt[0], vt_lo=vt[1])
    sv = summary_vt or vt
    summary = {
        "valid": True,
        "issues": [],
        "vin": 1.8,
        "shape": shape,
        "output": output,
        "frequency": frequency,
        "sample_rate": fs,
        "vt_rise": {"mean": sv[0], "std": 0.001},
        "vt_fall": {"mean": sv[1], "std": 0.001},
    }
    (folder / "summary.json").write_text(json.dumps(summary))
    lines = ["t_s,en_ain_v,en_out_v"] + [
        f"{a:.9g},{b:.9g},{c:.9g}" for a, b, c in zip(t, ain, out, strict=True)
    ]
    (folder / "waveform.csv").write_text("\n".join(lines) + "\n")
    return folder


def _sine_spec(tmp_path: Path, **kw) -> mf.FigureSpec:
    fields = {"name": "en_sine", "kind": "enable-sine", "title": "Enable comparator"}
    fields |= {"sim_signal": "/en", "sim_input": "/en_analog"} | kw
    if "sim" not in fields:
        fields["sim"] = _sine_sim(tmp_path)
    if "measured" not in fields:
        fields["measured"] = _sine_run(tmp_path)
    return mf.FigureSpec(**fields)


def test_sine_thresholds_take_the_first_crossing_and_count_chatter():
    t = np.linspace(0, 3e-3, 300001)
    ain, out = _schmitt_wave(t, chatter=3)
    th = mf.sine_thresholds(t, ain, out)
    assert th.vt_rise == pytest.approx(0.80, abs=1e-3)
    assert th.vt_fall == pytest.approx(0.79, abs=1e-3)  # the first fall, not the chatter's median
    assert th.hysteresis == pytest.approx(0.01, abs=2e-3)
    assert th.chatter == pytest.approx(3.0)  # extra toggles per falling edge, averaged over all edges / 2
    assert th.n_rise >= 2 and th.n_fall >= 2


def test_sine_thresholds_agree_with_the_bench_rule_without_chatter():
    from ldo_bench.analysis import schmitt_analysis

    fs = 2.0408e6
    t = np.arange(8192) / fs
    ain, out = _schmitt_wave(t, vt_hi=0.845, vt_lo=0.831)
    bench = schmitt_analysis(ain, out, fs, SINE_F)
    th = mf.sine_thresholds(t, ain, out)
    assert th.chatter == 0
    assert th.vt_rise == pytest.approx(bench.vt_rise, abs=1e-3)
    assert th.vt_fall == pytest.approx(bench.vt_fall, abs=1e-3)


def test_enable_sine_figure_plots_the_data_as_it_is(tmp_path):
    s = _sine_spec(tmp_path)
    sim, run = mf.read_sim_for(s), mf.read_run_for(s)
    mf.check_pair(s, sim, run)
    fig = mf.make_figure(s, sim, run)
    _time_ax, loop_ax = fig.axes[:2]
    ys = [
        np.asarray(line.get_ydata()) for line in loop_ax.get_lines() if not line.get_label().startswith("_")
    ]
    assert any(np.array_equal(y, sim.y) for y in ys)  # EN_OUT unaltered on the transfer curve
    assert any(np.array_equal(y, run.vout) for y in ys)
    lo, hi = loop_ax.get_xlim()
    assert lo < 0.79 < 0.845 < hi and hi - lo < 0.5  # zoomed on the thresholds
    assert "1 kHz" in fig.get_suptitle()


@pytest.mark.parametrize(
    ("run_kw", "message"),
    [
        ({"shape": "square"}, "square"),
        ({"output": "vout"}, "EN_OUT"),
        ({"summary_vt": (0.900, 0.831)}, "summary.json"),
        ({"frequency": 2e3}, "kHz"),
    ],
)
def test_enable_sine_pairs_that_dont_match_are_refused(tmp_path, run_kw, message):
    s = _sine_spec(tmp_path, measured=_sine_run(tmp_path, **run_kw))
    with pytest.raises(mf.ReportInputError, match=message):
        mf.check_pair(s, mf.read_sim_for(s), mf.read_run_for(s))


def test_enable_sine_needs_its_input_signal(tmp_path):
    with pytest.raises(ValueError, match="sim_input"):
        _sine_spec(tmp_path, sim_input=None)
    with pytest.raises(ValueError, match="sim_input"):
        spec(tmp_path, sim_input="/en_analog")  # only enable-sine has one


def test_summary_gives_the_thresholds_and_the_chatter(tmp_path):
    s = _sine_spec(tmp_path, sim=_sine_sim(tmp_path, chatter=2, name="chatter.csv"))
    rows = {m.label: m for m in mf.enable_sine_metrics(s, mf.read_sim_for(s), mf.read_run_for(s))}
    vt_plus = next(m for k, m in rows.items() if k.startswith("Threshold rising"))
    assert vt_plus.sim.number == pytest.approx(800, abs=1) and vt_plus.measured.number == pytest.approx(
        845, abs=1
    )
    chatter = next(m for k, m in rows.items() if k.startswith("Output chatter"))
    assert chatter.sim.number == pytest.approx(2.0)
    assert chatter.measured.number == 0


# --- Summary metrics: every number on the slides comes from here --------------------------------
def test_load_reg_change_from_1_to_20_ma_and_its_resistance():
    i = np.linspace(0.0, 0.025, 26)
    dv, r = mf.load_reg_change(i, 1.2 - 0.2 * i, (0.001, 0.020))  # 0.2 Ω
    assert dv.number == pytest.approx(-3.8)  # mV: 19 mA through 0.2 Ω
    assert r.number == pytest.approx(0.2)
    dv, r = mf.load_reg_change(i[i < 0.01], 1.2 - 0.2 * i[i < 0.01], (0.001, 0.020))  # never reaches 20 mA
    assert dv.number is None and r.number is None


def test_load_reg_rows_use_the_loads_both_sweeps_cover():
    sim = mf.SimCurve("/vout", {}, np.linspace(0.001, 0.020, 20), 1.2 - 0.1 * np.linspace(0.001, 0.020, 20))
    i = np.linspace(0.0, 0.0199, 24)
    run = mf.MeasuredRun(Path("run"), "load-reg", {}, i, 1.19 - 0.2 * i)
    dv, r = mf.load_reg_metrics(sim, run)
    assert "1.0 → 19.9 mA" in dv.label
    assert dv.sim.number == pytest.approx(-0.1 * 18.9) and dv.measured.number == pytest.approx(-0.2 * 18.9)
    assert r.measured.number == pytest.approx(0.2)


def test_line_reg_slope_is_a_fit_over_1v7_to_1v9_only():
    vin = np.round(np.arange(1.2, 1.901, 0.01), 3)
    vout = np.minimum(vin - 0.3, 1.1 + 0.05 * vin)  # 50 mV/V once regulating; a knee below
    assert mf.line_reg_slope(vin, vout).number == pytest.approx(50.0)
    assert mf.line_reg_slope(vin[vin < 1.6], vout[vin < 1.6]).number is None


def test_step_peak_is_the_drop_or_overshoot_from_the_level_before():
    t = np.linspace(-10e-6, 100e-6, 11001)  # 10 ns steps
    v = np.interp(t, [-10e-6, 0, 1e-6, 11e-6, 100e-6], [1.2, 1.2, 1.19, 1.196, 1.196])
    assert mf.step_peak(t, v, (-10e-6, 100e-6), direction=-1).number == pytest.approx(-10.0, abs=1e-6)
    up = 2 * 1.2 - v  # mirrored: an overshoot
    assert mf.step_peak(t, up, (-10e-6, 100e-6), direction=+1).number == pytest.approx(10.0, abs=1e-6)
    with pytest.raises(mf.ReportInputError, match="doesn't cover"):
        mf.step_peak(t, v, (-20e-6, 100e-6), direction=-1)


def test_step_peak_weights_sparse_samples_by_time():
    """Spectre writes few points where VOUT is flat: the level before is a mean over time."""
    t = np.r_[-10e-6, np.linspace(-1e-6, -1e-9, 100), 1e-7, 50e-6, 100e-6]
    v = np.where(t < -1e-6, 1.21, 1.2)  # 1.21 V for 9 µs, then 1.2 V for the last µs (many samples)
    v[t >= 0] = 1.19
    # over time: 1.21 -> 1.2 V linearly for 9 µs (mean 1.205 V), then 1.2 V for 1 µs. A plain mean
    # of the samples would be ~1.2001 V, all but the first sample being in the last µs.
    pre = (1.205 * 9 + 1.2 * 1) / 10
    got = mf.step_peak(t, v, (-10e-6, 100e-6), direction=-1).number
    assert got == pytest.approx((1.19 - pre) * 1e3, abs=0.01)


def test_temp_drift_over_the_measured_range_box_method():
    temp = np.linspace(-20.0, 120.0, 141)
    vref = 1.2 + 1e-6 * (temp - 40.0) ** 2
    span, ppm = mf.temp_drift(temp, vref, (10.0, 60.0))
    assert span.number == pytest.approx(0.9)  # mV: 900 µV at 10 °C down to 0 at 40 °C
    inside = vref[(temp >= 10) & (temp <= 60)]
    assert ppm.number == pytest.approx(0.9e-3 / (inside.mean() * 50.0) * 1e6, rel=1e-3)


def test_committed_summary_matches_what_the_bench_measured():
    """The table's measured column, worked out from the saved waveforms, agrees with the numbers
    ldo-bench computed on the day (summary.json), where the bench computed the same thing."""
    manifest = mf.read_manifest(mf.DEFAULT_MANIFEST)
    specs = {s.name: s for s in mf.load_manifest(mf.DEFAULT_MANIFEST)}
    loaded = {name: mf.read_figure(specs[name]) for name in manifest.summary.sources()}
    rows = {r.label: r for r in mf.summary_metrics(manifest.summary, loaded)}
    for edge, word in (("rising", "up"), ("falling", "down")):
        ld = json.loads((specs["load_tran"].measured / "summary.json").read_text())["edges"][edge]
        peak = next(r for k, r in rows.items() if k.startswith(f"Load step {word}"))
        assert peak.measured.number == pytest.approx(ld["deviation"] * 1e3, abs=0.3)
    assert sum("V_{IN}" in k and ("overshoot" in k or "drop" in k) for k in rows) == 2
    for key in ("Load regulation", "Line regulation", "Start-up delay", "span", "drift"):
        assert any(key in k for k in rows), key
    # iq: the bench's reading nearest 1.8 V (1.801 V), against the table's, interpolated to 1.8 V
    iq = json.loads((specs["iq"].measured / "summary.json").read_text())["states"]
    for state, what in (("enabled", "Quiescent"), ("disabled", "Shutdown")):
        k = min(range(len(iq[state]["vin"])), key=lambda i: abs(iq[state]["vin"][i] - 1.8))
        row = rows[f"{what} current, total input @ VIN 1.8 V"]
        assert row.measured.number == pytest.approx(iq[state]["current_a"][k] * 1e6, rel=0.01)


def _annotations_outside(fig) -> list[str]:
    fig.canvas.draw()
    out = []
    for ax in fig.axes:
        for text in ax.texts:
            box, panel = text.get_window_extent(), ax.bbox
            if box.x1 > panel.x1 or box.x0 < panel.x0:
                out.append(f"{ax.get_title()}: {text.get_text()!r}")
    return out


def test_dropout_labels_stay_inside_their_panel_on_the_committed_figures():
    for s in mf.load_manifest(mf.DEFAULT_MANIFEST):
        if s.kind != "line-reg":
            continue
        fig = mf.make_figure(s, mf.read_sim_for(s), mf.read_run_for(s))
        assert not _annotations_outside(fig), (s.name, _annotations_outside(fig))


def test_dc_measured_points_have_no_white_edge(tmp_path):
    """White marker edges wash out a dense series (the temperature curve) at slide size."""
    s = spec(tmp_path)
    fig = mf.make_figure(s, mf.read_sim_for(s), mf.read_run_for(s))
    pts = next(line for line in fig.axes[0].get_lines() if line.get_label() == s.measured_label)
    assert pts.get_markeredgecolor() != "white"


def test_summary_table_labels_fit_their_column(tmp_path):
    long = "Output chatter (extra EN_OUT edges per switch, bench at 2 MS/s)"  # was cut off
    rows = [mf.Metric(long, "", "{:.1f}", mf.Value(14.0), mf.Value(0.0))]
    summary = mf.SummarySpec(line_reg="x", sim_label="Simulation (tt)", measured_label="Measured (JAFWAK)")
    fig = mf.summary_figure(summary, rows)
    fig.canvas.draw()
    table = fig.axes[0].tables[0]
    for (r, c), cell in table.get_celld().items():  # every cell, the header row too
        text, box = cell.get_text().get_window_extent(), cell.get_window_extent()
        assert box.x0 <= text.x0 and text.x1 <= box.x1, (r, c, cell.get_text().get_text())
    for c in range(3):  # and the columns line up, header and body alike
        edges = {
            round(cell.get_window_extent().x1, 3) for (_, cc), cell in table.get_celld().items() if cc == c
        }
        assert len(edges) == 1, (c, edges)


def test_figures_use_the_stanford_palette(tmp_path):
    """Measured in Cardinal Red, simulation in Lagunita teal, as the deck's other plots."""
    s = spec(tmp_path)
    fig = mf.make_figure(s, mf.read_sim_for(s), mf.read_run_for(s))
    lines = {line.get_label(): line for line in fig.axes[0].get_lines()}
    assert lines[s.measured_label].get_color().lower() == "#8c1515"
    assert lines[s.sim_label].get_color().lower() == "#007c92"


# --- Iq (quiescent and shutdown current) -------------------------------------------------------
IQ_VIN = [1.4, 1.6, 1.8]


def iq_run(
    tmp_path: Path,
    rail: str = "total",
    *,
    enabled: list[float] | None = None,
    disabled: list[float] | None = None,
    floor: float = 8e-8,
    valid: bool = True,
    name: str | None = None,
) -> Path:
    """A saved iq run as the bench writes it: data.csv with state, vin_v, current_a, below_floor."""
    folder = tmp_path / (name or f"20261113-163627_JAFWAK_iq_{rail}")
    folder.mkdir(exist_ok=True)  # iq_spec's defaults may have made it already: rewritten below
    (folder / "meta.json").write_text(json.dumps({"test": "iq", "sim": False}))
    summary = {"valid": valid, "issues": [], "method": "series", "rail": rail, "floor_a": floor}
    (folder / "summary.json").write_text(json.dumps(summary))
    on = enabled or [28e-6, 32e-6, 34e-6]
    off = disabled or [1.4e-6, 1.7e-6, 1.9e-6]
    lines = ["state,vin_v,current_a,below_floor,floor_a,vout_v,valid,issues"]
    for state, currents in (("enabled", on), ("disabled", off)):
        for v, i in zip(IQ_VIN, currents, strict=True):
            lines.append(f"{state},{v},{i},{abs(i) < floor},{floor},0,True,")
    (folder / "data.csv").write_text("\n".join(lines) + "\n")
    return folder


def iq_spec(tmp_path: Path, **kw) -> mf.FigureSpec:
    fields = {
        "name": "iq",
        "kind": "iq",
        "title": "Supply current",
        "measured": iq_run(tmp_path),
        "measured_rails": [
            iq_run(tmp_path, "bgr", enabled=[10e-6, 11e-6, 12e-6], disabled=[1e-8, -2e-8, 3e-9])
        ],
    } | kw
    return mf.FigureSpec(**fields)


IQ_SIM = "/I0/PLUS X,/I0/PLUS Y\n1.4,2.9e-05\n1.8,3.3e-05\n1.9,3.4e-05\n"


def test_iq_needs_no_sim_but_every_other_kind_does(tmp_path):
    iq_spec(tmp_path)  # no sim: fine
    with pytest.raises(ValueError, match="needs a sim"):
        mf.FigureSpec(name="a", kind="line-reg", measured=tmp_path)


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        ({"kind": "line-reg", "sim": Path("s.csv"), "measured_rails": [Path("r")]}, "iq figures only"),
        ({"kind": "line-reg", "sim": Path("s.csv"), "sim_disabled": Path("d.csv")}, "iq figures only"),
        ({"kind": "iq", "sim": Path("s.csv")}, "sim_signal"),  # /vout isn't a current
        ({"kind": "iq", "sim_axis": "both"}, "shared"),
        ({"kind": "iq", "vout_range": (0, 1)}, "vout_range"),
    ],
)
def test_bad_iq_manifest_is_refused(extra, message):
    with pytest.raises(ValueError, match=message):
        mf.FigureSpec(**({"name": "a", "measured": Path("m")} | extra))


def test_reads_an_iq_run_by_state(tmp_path):
    r = mf.read_iq_run(iq_run(tmp_path, "bgr", disabled=[1e-8, 2e-6, 3e-6]))
    assert r.rail == "bgr" and r.floor_a == 8e-8
    assert r.states["enabled"].current.tolist() == [28e-6, 32e-6, 34e-6]
    assert r.states["disabled"].below_floor.tolist() == [True, False, False]
    assert r.states["disabled"].vin.tolist() == IQ_VIN


def test_iq_runs_on_the_enable_rail_or_invalid_are_refused(tmp_path):
    with pytest.raises(mf.ReportInputError, match="EN_VDD"):
        mf.read_iq_run(iq_run(tmp_path, "en"))
    with pytest.raises(mf.ReportInputError, match="not a valid run"):
        mf.read_iq_run(iq_run(tmp_path, valid=False, name="20261113-163154_JAFWAK_iq"))


def test_iq_measured_must_be_the_total_and_rails_single_rails(tmp_path):
    s = iq_spec(tmp_path, measured=iq_run(tmp_path, "ota"), measured_rails=[])
    with pytest.raises(mf.ReportInputError, match="total"):
        mf.read_iq_for(s)
    s = iq_spec(tmp_path, measured_rails=[iq_run(tmp_path, "total", name="20261113-170000_JAFWAK_iq")])
    with pytest.raises(mf.ReportInputError, match="one rail"):
        mf.read_iq_for(s)


def test_iq_figure_draws_every_run_on_both_panels_in_ua(tmp_path):
    s = iq_spec(tmp_path)
    fig = mf.make_iq_figure(s, mf.read_iq_for(s))
    on, off = fig.axes[:2]
    lines = _data_lines(on)
    assert lines["Total input"].get_ydata().tolist() == pytest.approx([28, 32, 34])  # µA, as measured
    assert lines["BGR_VDD"].get_ydata().tolist() == pytest.approx([10, 11, 12])
    off_lines = _data_lines(off)
    assert off_lines["Total input"].get_ydata().tolist() == pytest.approx([1.4, 1.7, 1.9])
    assert "Simulation" not in " ".join(_data_lines(on))  # no sim given: none drawn


def test_iq_points_under_the_floor_are_drawn_as_bounds_at_the_floor(tmp_path):
    s = iq_spec(tmp_path)
    fig = mf.make_iq_figure(s, mf.read_iq_for(s))
    off = _data_lines(fig.axes[1])
    assert "BGR_VDD" not in off  # every disabled BGR point is under the floor: no line, no number
    bound = off["BGR_VDD, under the DMM floor"]
    assert bound.get_ydata().tolist() == pytest.approx([0.08] * 3)  # the floor, 80 nA, in µA
    assert bound.get_marker() == "v" and bound.get_markerfacecolor() == "white"


def test_iq_figure_draws_the_sims_when_given(tmp_path):
    on = sim_csv(tmp_path, IQ_SIM, "iq_on.csv")
    off = sim_csv(tmp_path, IQ_SIM.replace("e-05", "e-06"), "iq_off.csv")
    s = iq_spec(tmp_path, sim=on, sim_disabled=off, sim_signal="/I0/PLUS", sim_label="Sim")
    fig = mf.make_iq_figure(s, mf.read_iq_for(s))
    assert _data_lines(fig.axes[0])["Sim"].get_ydata().tolist() == pytest.approx([29, 33, 34])
    assert _data_lines(fig.axes[1])["Sim"].get_ydata().tolist() == pytest.approx([2.9, 3.3, 3.4])


def test_iq_sim_must_be_in_amps(tmp_path):
    on = sim_csv(tmp_path, "/I0/PLUS X,/I0/PLUS Y\n1.4,29\n1.9,34\n", "iq_on.csv")  # µA, not A
    s = iq_spec(tmp_path, sim=on, sim_signal="/I0/PLUS")
    with pytest.raises(mf.ReportInputError, match="in A"):
        mf.read_iq_for(s)


def test_current_at_interpolates_and_gives_a_bound_under_the_floor():
    vin = np.array([1.7, 1.9])
    st = mf.IqState(vin, np.array([1.8e-6, 2.0e-6]), np.array([False, False]))
    assert mf.current_at(st, 8e-8, 1.8) == mf.Value(pytest.approx(1.9))  # µA, interpolated
    low = mf.IqState(vin, np.array([1e-8, -2e-8]), np.array([True, True]))
    assert mf.current_at(low, 8e-8, 1.8) == mf.Value(pytest.approx(0.08), "<")
    assert mf.current_at(st, 8e-8, 2.5).number is None  # outside the sweep: nothing made up


def test_summary_table_has_the_iq_rows(tmp_path):
    s = iq_spec(tmp_path)
    p = tmp_path / "figures.toml"
    p.write_text(
        f'[[figure]]\nname = "iq"\nkind = "iq"\nmeasured = "{s.measured.name}"\n'
        f'measured_rails = ["{s.measured_rails[0].name}"]\n[summary]\niq = "iq"\n'
    )
    assert mf.main(["--manifest", str(p)]) == 0
    with (tmp_path / "figures" / "summary.csv").open(encoding="utf-8") as fh:
        by = {r[0]: r[1:] for r in list(csv.reader(fh))[1:]}
    assert by["Quiescent current, total input @ VIN 1.8 V"] == ["µA", "n/a", "34.0"]
    assert by["Quiescent current, BGR_VDD @ VIN 1.8 V"] == ["µA", "n/a", "12.0"]
    assert by["Shutdown current, total input @ VIN 1.8 V"] == ["µA", "n/a", "1.90"]
    assert by["Shutdown current, BGR_VDD @ VIN 1.8 V"] == ["µA", "n/a", "< 0.08"]
    assert {f.stem for f in (tmp_path / "figures").glob("*.pdf")} == {"iq", "summary"}


# --- PSRR without a sim (until it is exported) -------------------------------------------------
def test_psrr_figure_draws_the_measurement_alone_when_there_is_no_sim(tmp_path):
    s = psrr_spec(tmp_path, sim=None, sim_signal="/vout")
    _, sim, run = mf.read_figure(s)
    assert sim is None
    (ax,) = mf.make_figure(s, sim, run).axes
    lines = _data_lines(ax)
    assert s.sim_label not in lines  # nothing drawn for the sim
    assert lines[s.measured_label].get_ydata().tolist() == [26.8, 41.0, 53.9]  # as measured
    assert ax.get_xscale() == "log"


def test_psrr_without_a_sim_fills_the_table_with_na(tmp_path):
    s = psrr_spec(tmp_path, sim=None, sim_signal="/vout")
    p = tmp_path / "figures.toml"
    p.write_text(
        f'[[figure]]\nname = "psrr"\nkind = "psrr"\nmeasured = "{s.measured.name}"\n'
        '[summary]\npsrr = "psrr"\npsrr_freqs_hz = [1e3, 1e4]\n'
    )
    assert mf.main(["--manifest", str(p)]) == 0
    with (tmp_path / "figures" / "summary.csv").open(encoding="utf-8") as fh:
        by = {r[0]: r[2:] for r in list(csv.reader(fh))[1:]}
    assert by["PSRR @ 1 kHz"] == ["n/a", "41.0"]
    assert by["PSRR @ 10 kHz"] == ["n/a", "53.9"]


# --- Measured points joined by a line (load-reg, psrr) -----------------------------------------
def test_load_reg_measured_points_are_joined_in_load_order(tmp_path):
    s = spec(tmp_path, "load-reg")
    (ax,) = mf.make_figure(s, mf.read_sim_for(s), mf.read_run_for(s)).axes
    pts = _data_lines(ax)[s.measured_label]
    assert pts.get_linestyle() == "-" and pts.get_marker() == "o"
    assert pts.get_xdata().tolist() == [0.0, 10.0, 20.0]  # mA, sorted: the line doesn't double back


def test_line_reg_measured_points_stay_unjoined(tmp_path):
    s = spec(tmp_path)
    (ax,) = mf.make_figure(s, mf.read_sim_for(s), mf.read_run_for(s)).axes
    assert _data_lines(ax)[s.measured_label].get_linestyle() == "None"


def test_psrr_measured_points_are_joined_through_the_floor_points(tmp_path):
    s = psrr_spec(tmp_path, sim=None, sim_signal="/vout")
    _, sim, run = mf.read_figure(s)
    (ax,) = mf.make_figure(s, sim, run).axes
    joined = [
        ln for ln in ax.get_lines() if ln.get_linestyle() == "-" and ln.get_color() == mf.MEASURED_COLOR
    ]
    assert len(joined) == 1
    assert joined[0].get_xdata().tolist() == [100.0, 1000.0, 1e4, 1e5]  # every point, the bound too
    assert not joined[0].get_label() or joined[0].get_label().startswith("_")  # not in the legend


def test_psrr_legend_is_under_the_figure_with_the_measured_entry_joined(tmp_path):
    s = psrr_spec(tmp_path)
    fig = mf.make_figure(s, mf.read_sim_for(s), mf.read_run_for(s))
    assert fig.axes[0].get_legend() is None  # not on the panel: one legend under the figure
    (leg,) = fig.legends
    fig.canvas.draw()
    assert leg.get_window_extent().y1 <= fig.axes[0].get_window_extent().y0  # below the panel
    entry = leg.get_lines()[[t.get_text() for t in leg.get_texts()].index(s.measured_label)]
    assert entry.get_linestyle() == "-" and entry.get_marker() == "o"
