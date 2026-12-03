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
        assert s.sim.is_file(), s.sim
        assert s.measured.is_dir(), s.measured


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        (
            '[[figure]]\nname="a"\nkind="load-reg"\nsim="s"\nmeasured="m"\nzoom_x=[1.7,1.9]\n',
            "line-reg and temp-curve figures only",
        ),
        ('[[figure]]\nname="a"\nkind="line-reg"\nsim="s"\nmeasured="m"\nzoom_x=[1.9,1.7]\n', "low < high"),
        ('[[figure]]\nname="a"\nkind="line-reg"\nsim="s"\nmeasured="m"\ncolour="red"\n', "colour"),
        ('[[figure]]\nname="a"\nkind="psrr"\nsim="s"\nmeasured="m"\n', "kind"),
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
    sim, run = mf.read_sim_csv(s.sim), mf.read_run_for(s)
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
