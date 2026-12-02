"""make_figures.py: Cadence CSVs and ldo-bench runs in, sim-vs-measured figures out, nothing altered."""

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
    for name in ("load_reg.csv", "line_reg_1mA.csv", "line_reg_20mA.csv"):
        c = mf.read_sim_csv(REPO / "sim_results" / name)
        assert c.signal == "/vout" and len(c.x) > 30


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a,b\n1,2\n3,4\n", "isn't a Cadence"),
        ("/vout X,/vout Y,/x Y\n1,2,3\n2,3,4\n", "expected 2 columns"),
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
        mf.check_pair(s, mf.read_sim_csv(s.sim), mf.read_run(s.measured, s.kind))


def test_load_reg_sim_must_be_in_amps(tmp_path):
    s = spec(tmp_path, "load-reg", sim=sim_csv(tmp_path, "/vout X,/vout Y\n1,1.2\n20,1.19\n", "ma.csv"))
    with pytest.raises(mf.ReportInputError, match="load current in A"):
        mf.check_pair(s, mf.read_sim_csv(s.sim), mf.read_run(s.measured, s.kind))


# --- Manifest --------------------------------------------------------------------------------
def test_the_committed_manifest_is_valid_and_its_files_exist():
    specs = mf.load_manifest(mf.DEFAULT_MANIFEST)
    assert {s.name for s in specs} >= {"load_reg", "line_reg_1mA", "line_reg_20mA"}
    for s in specs:
        assert s.sim.is_file(), s.sim
        assert s.measured.is_dir(), s.measured


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        (
            '[[figure]]\nname="a"\nkind="load-reg"\nsim="s"\nmeasured="m"\nzoom_vin=[1.7,1.9]\n',
            "line-reg figures only",
        ),
        ('[[figure]]\nname="a"\nkind="line-reg"\nsim="s"\nmeasured="m"\nzoom_vin=[1.9,1.7]\n', "low < high"),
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
    sim, run = mf.read_sim_csv(s.sim), mf.read_run(s.measured, s.kind)
    fig = mf.make_figure(s, sim, run)
    (ax,) = fig.axes
    lines = _data_lines(ax)
    assert np.array_equal(lines["Simulation"].get_ydata(), sim.y)  # no offset, no scaling
    assert np.array_equal(lines["Measured"].get_ydata(), run.vout)
    fig.canvas.draw()
    assert ax.yaxis.get_offset_text().get_text() == ""  # absolute volts, no "+1.19"
    assert ax.get_ylabel() == mf.VOUT_LABEL
    assert "1.0 mA" in fig.get_suptitle()  # the condition from the run's summary


def test_load_reg_x_axis_in_ma(tmp_path):
    s = spec(tmp_path, "load-reg")
    sim, run = mf.read_sim_csv(s.sim), mf.read_run(s.measured, s.kind)
    (ax,) = mf.make_figure(s, sim, run).axes
    lines = _data_lines(ax)
    assert np.allclose(lines["Simulation"].get_xdata(), sim.x * 1e3)
    assert np.allclose(lines["Measured"].get_xdata(), run.x * 1e3)
    assert "mA" in ax.get_xlabel()


def test_zoom_panel_shows_only_its_range(tmp_path):
    s = spec(tmp_path, zoom_vin=(1.75, 1.9))
    fig = mf.make_figure(s, mf.read_sim_csv(s.sim), mf.read_run(s.measured, s.kind))
    full, zoom = fig.axes
    assert len(_data_lines(full)["Measured"].get_xdata()) == 3
    assert _data_lines(zoom)["Measured"].get_xdata().tolist() == [1.8, 1.9]
    assert zoom.get_xlim() == (1.75, 1.9)
    assert full.get_legend() is not None and zoom.get_legend() is None


def test_zoom_with_no_data_is_refused(tmp_path):
    s = spec(tmp_path, zoom_vin=(2.5, 3.0))
    with pytest.raises(mf.ReportInputError, match="holds no"):
        mf.make_figure(s, mf.read_sim_csv(s.sim), mf.read_run(s.measured, s.kind))


def test_vout_range_sets_the_axis_and_never_cuts_data(tmp_path):
    s = spec(tmp_path, vout_range=(1.0, 1.3))
    sim, run = mf.read_sim_csv(s.sim), mf.read_run(s.measured, s.kind)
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
