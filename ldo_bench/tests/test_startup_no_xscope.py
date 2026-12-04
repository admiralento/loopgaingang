"""enable-startup --no-xscope: VOUT timing from the AD2 alone, and the EN-referenced startup / shutdown times."""

import json

import numpy as np
import pytest
from helpers import invoke

from ldo_bench.bench import open_bench
from ldo_bench.procedures import startup


def _su(cfg):
    return cfg.startup.model_copy(update={"averages": 2})


def test_no_xscope_run_is_valid_and_says_iin_wasnt_measured(jafwak):
    with open_bench(jafwak, sim=True, use_xscope=False) as b:
        res = startup.run(b, _su(jafwak), measure_iin=False)
        wiring = b.last_wiring
    assert not res.issues, res.issues
    s = res.summary()
    assert s["valid"] is True
    assert s["input_current"] == "not measured (--no-xscope)"
    assert all(e["iin"] is None for e in s["edges"].values())
    assert not any(k.endswith("_iin.csv") for k in res.extra_csvs())
    assert "54621A" not in wiring
    assert "not measured (--no-xscope)" in res.report()
    startup.plot(res, "x")


def test_missing_xscope_without_the_flag_is_still_invalid(jafwak):
    with open_bench(jafwak, sim=True, use_xscope=False) as b:
        res = startup.run(b, _su(jafwak))
    assert any("input current wasn't measured" in i for i in res.issues)
    assert res.summary()["valid"] is False


def test_en_referenced_times_on_sim(jafwak):
    """Startup: EN_IN crossing VIN/2 to VOUT at 99 % of its final level; shutdown: to 10 % of its on level."""
    with open_bench(jafwak, sim=True, use_xscope=False) as b:
        res = startup.run(b, _su(jafwak), measure_iin=False)
        m = b.sim_model
    on, off = res.edges
    assert on.en_timing.t_en == pytest.approx(
        m.en_delay, abs=2 / (_su(jafwak).n_samples / _su(jafwak).window)
    )
    # the 99 % point is after the 90 % one, and both are measured from the same VOUT
    assert on.en_timing.t_vout > on.vout_m.t90
    assert on.en_timing.time == pytest.approx(on.en_timing.t_vout - on.en_timing.t_en)
    i = np.searchsorted(on.t, on.en_timing.t_vout)
    assert on.vout[i] >= 0.99 * on.vout_m.after - 1e-3
    assert np.isfinite(off.en_timing.time) and off.en_timing.time > 0
    j = np.searchsorted(off.t, off.en_timing.t_vout)
    assert off.vout[j] <= 0.10 * off.vout_m.before + 1e-3
    s = res.summary()["edges"]
    assert s["rising"]["startup_s"] == pytest.approx(on.en_timing.time)
    assert s["falling"]["shutdown_s"] == pytest.approx(off.en_timing.time)


def test_en_timing_is_nan_when_en_never_crosses():
    t = np.linspace(-1e-3, 9e-3, 1001)
    vout = np.where(t > 2e-3, 1.2, 0.0)
    tm = startup.en_timing(t, np.zeros_like(t), vout, "rising", threshold=0.9, before=0.0, after=1.2)
    assert not np.isfinite(tm.t_en) and not np.isfinite(tm.time)


def test_en_timing_interpolates_crossings():
    t = np.array([-1.0, 0.0, 1.0, 2.0, 3.0, 4.0])
    en = np.array([0.0, 0.0, 1.8, 1.8, 1.8, 1.8])  # crosses 0.9 V at t = 0.5
    vout = np.array([0.0, 0.0, 0.0, 0.0, 1.0, 1.0])  # crosses 0.99 at t = 2.99
    tm = startup.en_timing(t, en, vout, "rising", threshold=0.9, before=0.0, after=1.0)
    assert tm.t_en == pytest.approx(0.5)
    assert tm.t_vout == pytest.approx(2.99)
    assert tm.time == pytest.approx(2.49)


def _cfg_without_xscope(tmp_path) -> str:
    """configs/jafwak.toml with [xscope] enabled = false."""
    from pathlib import Path

    text = (Path(__file__).parents[1] / "configs" / "jafwak.toml").read_text(encoding="utf-8")
    old = "[xscope]                     # Agilent 54621A on RS-232: cross-check of every transient edge (optional)\nenabled = true"
    assert old in text
    p = tmp_path / "cfg.toml"
    p.write_text(text.replace(old, old.replace("enabled = true", "enabled = false")), encoding="utf-8")
    return str(p)


def test_cli_no_xscope_saves_a_valid_run(tmp_path):
    r = invoke(
        "enable-startup", "--sim", "--save-sim", "--yes", "--no-xscope", "--avg", "2", "-o", str(tmp_path)
    )
    assert r.exit_code == 0, r.output
    (run,) = (tmp_path / "enable-startup").glob("*_SIM")
    s = json.loads((run / "summary.json").read_text())
    assert s["valid"] is True and s["input_current"] == "not measured (--no-xscope)"
    assert not list(run.glob("*_iin.csv"))


def test_cli_without_the_flag_refuses_a_config_with_xscope_disabled(tmp_path):
    r = invoke("enable-startup", "-c", _cfg_without_xscope(tmp_path), "--sim", "--yes", "-o", str(tmp_path))
    assert r.exit_code == 2 and "[xscope] must be enabled" in r.output


def test_cli_no_xscope_runs_with_xscope_disabled(tmp_path):
    cfg = _cfg_without_xscope(tmp_path)
    r = invoke(
        "enable-startup", "-c", cfg, "--sim", "--yes", "--no-xscope", "--avg", "2", "-o", str(tmp_path)
    )
    assert r.exit_code == 0, r.output
