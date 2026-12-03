"""Plots show VOUT / VREF in absolute volts: no "VOUT minus 1.19 V" axes and no matplotlib "+1.19" offset."""

import numpy as np
import pytest
from helpers import config_path
from typer.testing import CliRunner

from ldo_bench import plotting
from ldo_bench.bench import open_bench
from ldo_bench.cli import app
from ldo_bench.compare import compare, load_run
from ldo_bench.compare import plot as compare_plot
from ldo_bench.procedures import line_reg, load_reg, vref_line


def _volt_axes(fig) -> list:
    """The axes whose y label is in volts (V), the ones that must read absolute."""
    return [ax for ax in fig.axes if ax.get_ylabel().endswith("(V)")]


def _assert_absolute(fig, expected_v: float) -> None:
    """Every voltage axis: no offset text, no 'minus' / 'change' label, data near expected_v (V)."""
    fig.canvas.draw()  # the offset text is only decided at draw time
    for ax in fig.axes:
        label = ax.get_ylabel()
        assert "minus" not in label and "change" not in label, label
        assert "(mV)" not in label, label
        assert ax.yaxis.get_offset_text().get_text() == "", f"{label}: axis offset shown"
    axes = _volt_axes(fig)
    assert axes, [ax.get_ylabel() for ax in fig.axes]
    for ax in axes:
        ys = np.concatenate([line.get_ydata() for line in ax.get_lines() if len(line.get_ydata()) > 1])
        assert np.nanmedian(ys) == pytest.approx(expected_v, abs=0.1)


def test_load_reg_plot_is_absolute(jafwak):
    with open_bench(jafwak, sim=True) as b:
        res = load_reg.run(b, jafwak.load_reg)
    fig = load_reg.plot(res, "x")
    _assert_absolute(fig, res.reg.v_at_i_min)
    plotting.close(fig)


def test_line_reg_plot_is_absolute(jafwak):
    with open_bench(jafwak, sim=True) as b:
        res = line_reg.run(b, jafwak.line_reg)
    fig = line_reg.plot(res, "x")
    assert len(_volt_axes(fig)) == 2  # the whole sweep and the zoom on the fit range
    _assert_absolute(fig, res.reg.v_ref)
    plotting.close(fig)


def test_vref_line_plot_is_absolute(jafwak):
    with open_bench(jafwak, sim=True) as b:
        res = vref_line.run(b, jafwak.vref_line)
    fig = vref_line.plot(res, "x")
    _assert_absolute(fig, res.reg.v_ref)
    plotting.close(fig)


def test_no_axis_offset_even_on_a_narrow_range():
    """The style turns matplotlib's offset off globally: a 20 µV span around 1.19 V reads in volts."""
    fig, ax = plotting.figure()
    ax.plot([0, 1], [1.19000, 1.19002])
    fig.canvas.draw()
    assert ax.yaxis.get_offset_text().get_text() == ""
    plotting.close(fig)


@pytest.mark.parametrize("test", ["load-reg", "line-reg", "load-tran"])
def test_compare_plot_is_absolute(tmp_path, test):
    runs = []
    for extra in ([], ["--vref", "ext"]):
        r = CliRunner().invoke(
            app, [test, "-c", config_path(), "--sim", "--save-sim", "-o", str(tmp_path), *extra]
        )
        assert r.exit_code in (0, 3), r.output
        runs.append(max((tmp_path / test).glob("2*"), key=lambda p: p.stat().st_mtime_ns))
    res = compare(load_run(runs[0]), load_run(runs[1]))
    fig = compare_plot(res, "x")
    _assert_absolute(fig, 1.2)
    plotting.close(fig)


def test_transient_vout_axes_are_absolute(jafwak):
    """load-tran / line-tran (the shared transient.plot_edges) already plot VOUT in V; keep it that way."""
    from ldo_bench.procedures import load_tran

    with open_bench(jafwak, sim=True) as b:
        res = load_tran.run(b, jafwak.load_tran, jafwak.analysis)
    fig = load_tran.plot(res, "x")
    fig.canvas.draw()
    for ax in fig.axes:
        if ax.get_ylabel().startswith("VOUT"):
            assert ax.get_ylabel().endswith("(V)")
            assert ax.yaxis.get_offset_text().get_text() == ""
    plotting.close(fig)
