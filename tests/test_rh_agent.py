"""Finite-sequence evaluation tests for the observational RH subagent."""
import json
import math
from statistics import fmean

import pytest

from wengold.learn.assumptions import KNOWN_ASSUMPTIONS
from wengold.learn.rh_agent import _SAMPLE, run


def test_reference_report_is_offline_and_reproducible(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = run()
    assert json.loads(json.dumps(result, allow_nan=False)) == run()
    assert list(tmp_path.iterdir()) == []
    assert result["rh_status"] == KNOWN_ASSUMPTIONS["RH"].status
    assert "cannot prove or disprove" in result["scope"]
    assert result["n_zeros"] == 128
    assert (result["train_size"], result["test_size"]) == (98, 25)
    assert result["metrics"]["ridge"]["mae"] == pytest.approx(0.591419103151526)
    assert result["metrics"]["recent_mean"]["mae"] == pytest.approx(0.6268535592775478)
    assert result["best_baseline"] == "local_spacing"
    assert result["metrics"]["local_spacing"]["mae"] == pytest.approx(0.5642143537527126)
    for row in result["predictions"]:
        t = _SAMPLE[row["index"] - 2]
        assert row["local_spacing"] == pytest.approx(math.tau / math.log(t / math.tau))
    assert [r["index"] for r in result["predictions"]] == list(range(104, 129))


def test_predictions_use_only_preceding_gaps():
    original = run()
    for pos in (103, 110, 127):
        altered = list(_SAMPLE)
        altered[pos] += 0.01
        updated = run(altered)
        assert updated["model"] == original["model"]
        for a, b in zip(original["predictions"], updated["predictions"]):
            if a["index"] <= pos + 1:
                for name in updated["metrics"]:
                    assert b[name] == a[name]
            if a["index"] == pos + 1:
                assert b["actual"] == pytest.approx(a["actual"] + 0.01)


def test_ridge_fit_satisfies_training_normal_equations():
    result = run()
    model = result["model"]
    ybar = model["target_mean"]
    lag = model["lags"]
    gaps = [b - a for a, b in zip(_SAMPLE, _SAMPLE[1:])]
    grad = [0.0] * lag
    for i in range(lag, lag + result["train_size"]):
        x = [(v - c) / ybar for v, c in zip(gaps[i-lag:i], model["centers"])]
        residual = sum(a * w for a, w in zip(x, model["weights"])) - (gaps[i] - ybar) / ybar
        for k, value in enumerate(x):
            grad[k] += residual * value
    for delta, weight in zip(grad, model["weights"]):
        assert abs(delta + model["penalty"] * weight) < 1e-12


def test_baselines_and_error_metrics():
    series = [float(i**2 + 2 * (i % 3)) for i in range(1, 70)]
    original = list(series)
    result = run(series)
    assert series == original and "unverified" in result["source"]
    assert "local_spacing" not in result["metrics"]
    rows = result["predictions"]
    gaps = [b - a for a, b in zip(series, series[1:])]
    for row in rows:
        idx = row["index"] - 2
        assert row["actual"] == gaps[idx]
        assert row["last_gap"] == gaps[idx - 1]
        assert row["recent_mean"] == fmean(gaps[idx - 4:idx])
        assert row["train_mean"] == fmean(gaps[4:4 + result["train_size"]])
    for name, metrics in result["metrics"].items():
        errors = [r[name] - r["actual"] for r in rows]
        assert metrics["mae"] == pytest.approx(fmean(map(abs, errors)))
        assert metrics["rmse"] == pytest.approx(math.sqrt(fmean(e*e for e in errors)))


def test_constant_gaps_do_not_require_variance():
    report = run(list(range(1, 33)))
    assert all(m["mae"] == m["rmse"] == 0.0 for m in report["metrics"].values())


@pytest.mark.parametrize("bad", [
    {}, "1" * 32, b" " * 32, [], list(range(1, 32)), range(1, 10002),
    [True] + list(range(2, 33)), ["1"] + list(range(2, 33)),
    list(range(32)), list(range(1, 32)) + [31], list(range(1, 32)) + [30],
    list(range(1, 32)) + [float("nan")], list(range(1, 32)) + [float("inf")],
    list(range(1, 32)) + [10**400],
])
def test_reject_invalid_ordinates(bad):
    with pytest.raises(ValueError):
        run(bad)
