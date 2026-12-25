"""Read-only RH research agent for one-step prediction of observed zeta-zero gaps.

This experiment asks about prediction accuracy on a finite sequence. It neither
assumes RH nor checks whether there are any off-line zeros. No project or ledger
is opened. See docs/RH_AGENT.md for provenance and evaluation details.
"""
from __future__ import annotations

from collections.abc import Sequence
from math import fsum, isfinite, log, sqrt, tau
from statistics import fmean

from .assumptions import KNOWN_ASSUMPTIONS

# Generated using float(mp.im(mp.zetazero(i))) at mp.dps=32 for i=1,...,128.
# Keeping the sample here makes the offline run work from a wheel or checkout.
_SAMPLE = (
    14.134725141734695, 21.022039638771556, 25.01085758014569, 30.424876125859512,
    32.93506158773919, 37.586178158825675, 40.9187190121475, 43.327073280915,
    48.00515088116716, 49.7738324776723, 52.970321477714464, 56.44624769706339,
    59.34704400260235, 60.83177852460981, 65.1125440480816, 67.07981052949417,
    69.54640171117398, 72.0671576744819, 75.70469069908393, 77.1448400688748,
    79.33737502024937, 82.91038085408603, 84.73549298051705, 87.42527461312523,
    88.80911120763446, 92.49189927055849, 94.65134404051989, 95.87063422824531,
    98.83119421819369, 101.31785100573138, 103.72553804047834, 105.44662305232609,
    107.1686111842764, 111.02953554316967, 111.87465917699264, 114.32022091545271,
    116.22668032085755, 118.79078286597621, 121.37012500242065, 122.94682929355258,
    124.25681855434577, 127.5166838795965, 129.57870419995606, 131.08768853093267,
    133.4977372029976, 134.75650975337388, 138.11604205453344, 139.7362089521214,
    141.12370740402113, 143.11184580762063, 146.0009824867655, 147.42276534255961,
    150.05352042078488, 150.92525761224147, 153.0246938111989, 156.11290929423788,
    157.59759181759406, 158.8499881714205, 161.18896413759603, 163.030709687182,
    165.5370691879004, 167.1844399781745, 169.09451541556882, 169.9119764794117,
    173.41153651959155, 174.75419152336573, 176.44143429771043, 178.37740777609997,
    179.916484020257, 182.20707848436646, 184.8744678483875, 185.59878367770747,
    187.22892258350186, 189.41615865601693, 192.0266563607138, 193.0797266038457,
    195.26539667952923, 196.87648184095832, 198.01530967625192, 201.2647519437038,
    202.49359451414054, 204.18967180310455, 205.3946972021633, 207.90625888780622,
    209.57650971685626, 211.6908625953653, 213.34791935971268, 214.54704478349143,
    216.1695385082637, 219.0675963490214, 220.714918839314, 221.43070555469333,
    224.00700025460432, 224.9833246695823, 227.4214442796793, 229.33741330552536,
    231.25018870049917, 231.98723525318024, 233.6934041789083, 236.5242296658162,
    237.7698204809252, 239.55547757332764, 241.04915779621658, 242.8232719342226,
    244.07089849707816, 247.1369900748975, 248.10199006014847, 249.5736896447072,
    251.014947795016, 253.06998674799948, 255.30625645491403, 256.38071369443446,
    258.6104394915314, 259.874406989678, 260.8050845045969, 263.57389390487015,
    265.55785183887633, 266.6149737815011, 267.92191508282406, 269.9704490239976,
    271.494055641645, 273.4596091884033, 275.58749264934386, 276.4520495031329,
    278.25074352984194, 279.22925092774517, 282.4651147650521, 283.2111857332339,
)
_LAGS = 4
_MODELS = ("ridge", "train_mean", "last_gap", "recent_mean")


def _validate(values):
    if (not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray))
            or not 32 <= len(values) <= 10_000):
        raise ValueError("Expected an array of 32 to 10,000 ordinates.")
    result = []
    for i, value in enumerate(values, 1):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not 0 < value <= 1e12 or not isfinite(value)):
            raise ValueError(f"Ordinate {i} must be a finite number in (0, 1e12].")
        x = float(value)
        if result and x <= result[-1]:
            raise ValueError(f"Ordinates must increase strictly at position {i}.")
        result.append(x)
    return result


def _fit(train):
    """Fit the four-lag ridge model with an unpenalized intercept, using only train."""
    # Use one training scale for every gap. In scaled units the L2 penalty is 1.
    y_mean = fmean(train[_LAGS:])
    scale = max(y_mean, 1e-12)
    columns = [train[k:len(train) - _LAGS + k] for k in range(_LAGS)]
    means = [fmean(col) for col in columns]
    x = [[(v - mean) / scale for v in col] for col, mean in zip(columns, means)]
    y = [(v - y_mean) / scale for v in train[_LAGS:]]

    def dot(a, b):
        return fsum(u * v for u, v in zip(a, b))

    # Solve (X^T X + I) w = X^T y. The regularized matrix is positive definite.
    rows = [[dot(col, other) + (i == j) for j, other in enumerate(x)]
            + [dot(col, y)] for i, col in enumerate(x)]
    for i, row in enumerate(rows):
        pivot = row[i]
        for j in range(i, _LAGS + 1):
            row[j] /= pivot
        for k, other in enumerate(rows):
            if k != i:
                factor = other[i]
                for j in range(i, _LAGS + 1):
                    other[j] -= factor * row[j]
    weights = [row[-1] for row in rows]
    return y_mean, means, weights


def run(ordinates: Sequence[float] | None = None) -> dict:
    """Evaluate a chronological holdout and return a JSON-ready research report."""
    values = _validate(_SAMPLE if ordinates is None else ordinates)
    gaps = [b - a for a, b in zip(values, values[1:])]
    train_size = (len(gaps) - _LAGS) * 4 // 5
    cut = _LAGS + train_size
    mean, centers, weights = _fit(gaps[:cut])
    predictions = []
    for i in range(cut, len(gaps)):
        # At each time only preceding *observed* gaps are available to predictors.
        past = gaps[i - _LAGS:i]
        forecast = mean + fsum(w * (v - c) for w, v, c in zip(weights, past, centers))
        predictions.append({
            "index": i + 2,  # position of the right ordinate in a one-based input
            "actual": gaps[i], "ridge": forecast, "train_mean": mean,
            "last_gap": past[-1], "recent_mean": fmean(past),
        })

        # Inverse smooth zero density, using the left endpoint only. An
        # arbitrary user array need not be a collection of zeta ordinates.
        if ordinates is None:
            predictions[-1]["local_spacing"] = tau / log(values[i] / tau)

    metrics = {}
    methods = _MODELS + (("local_spacing",) if ordinates is None else ())
    for name in methods:
        errors = [abs(row[name] - row["actual"]) for row in predictions]
        metrics[name] = {"mae": fmean(errors), "rmse": sqrt(fmean(e * e for e in errors))}
    baseline = min(methods[1:], key=lambda name: metrics[name]["mae"])
    label = {"recent_mean": "four-gap mean", "train_mean": "training mean",
             "last_gap": "previous gap", "local_spacing": "local spacing"}[baseline]
    return {
        "agent": "RH research",
        "rh_status": KNOWN_ASSUMPTIONS["RH"].status,
        "source": ("mpmath 1.3.0, first 128 critical-line ordinates"
                   if ordinates is None else "User-supplied ordinates, unverified"),
        "n_zeros": len(values), "train_size": train_size, "test_size": len(predictions),
        "model": {"lags": _LAGS, "weights": weights, "centers": centers,
                  "target_mean": mean, "penalty": 1.0},
        "metrics": metrics, "predictions": predictions, "best_baseline": baseline,
        "summary": (f"Holdout MAE was {metrics['ridge']['mae']:.5g} for ridge and "
                    f"{metrics[baseline]['mae']:.5g} for the best baseline ({label})."),
        "scope": ("One-step gap forecasts on a finite sequence. This experiment cannot "
                  "prove or disprove RH and produces no RTL verification verdict."),
    }
