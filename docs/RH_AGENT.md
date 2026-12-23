# RH research agent

This local experiment asks how accurately the previous four observed gaps between consecutive zeta-zero ordinates predict the next gap. It reads a finite sequence and returns an evaluation report. It does not call a language model, read RTL, change a project, or record a signoff decision.

## Run it

In WENGOLD Desktop, open **Agents → RH research**. The command line also supports a custom dataset and JSON output.

```sh
sh wengold.sh learn rh
sh wengold.sh learn rh --json
sh wengold.sh learn rh ordinates.json --json
```

The optional file is a JSON array of 32 to 10,000 strictly increasing, positive, finite numbers up to 1e12. Preserve their original order. Supply ordinates (imaginary parts) directly. The program calculates the gaps. The agent checks numeric validity and order only. It cannot tell whether a supplied value belongs to a zero, whether the sequence is complete, or whether an entry was rounded. A custom report marks its source as unverified.

## Read the result

The demo has 128 ordinates and 127 adjacent gaps. The first four gaps supply the initial history, leaving 123 prediction targets. The first 98 targets train the model. The final 25 form a chronological holdout.

| Predictor | Mean absolute error | Root mean square error |
| --- | ---: | ---: |
| Local spacing estimate | 0.56421 | 0.67077 |
| Ridge regression | 0.59142 | 0.67306 |
| Mean of preceding four gaps | 0.62685 | 0.76658 |
| Training target mean | 0.67097 | 0.80174 |
| Previous gap | 0.92440 | 1.14668 |

Both errors are in ordinate units, and smaller values indicate more accurate forecasts. The local spacing estimate had the smallest error on this short holdout. Ridge improved on the three historical baselines. The windows overlap and predictions share data. The comparison gives no assurance of a similar result on another interval.

The additional mathematical baseline uses the last observed ordinate T to estimate the mean gap as 2π / log(T / (2π)). This is the reciprocal of the usual smooth density estimate. See [Meckes, The Random Matrix Theory of the Classical Compact Groups, §7.3](https://case.edu/artsci/math/esmeckes/Haar_book.pdf#page=203). We added this comparison after the initial run. The error therefore describes this sample only. The application omits this baseline for arbitrary custom sequences because their origin is unknown.

For each target, the features are the four preceding observed gaps in chronological order. Each feature column and the target are centered on their own training means. All five columns are divided by the training target mean with a floor of 1e-12. The fixed ridge objective is the sum of squared errors plus the sum of squared weights. No intercept penalty is applied. After fitting once on the first 80% of eligible targets (rounded down), the model predicts one step at a time. A newly observed gap can enter the next window. The weights and training scales stay fixed. The JSON field `predictions[].index` gives the one-based position of the right endpoint of that gap within the input.

## Mathematical scope and sample provenance

WENGOLD reads `rh_status` from its existing RH entry in `KNOWN_ASSUMPTIONS`. The sample contains only points on the critical line by construction. Neither accurate nor inaccurate gap forecasts can establish whether any nontrivial zero lies off that line. The experiment cannot prove or disprove the Riemann Hypothesis.

The built-in sample was computed locally using [mpmath 1.3.0, zetazero](https://mpmath.org/doc/current/functions/zeta.html#mpmath.zetazero) and rounded to Python floats. The packaged values require no runtime dependency. To reproduce them with mpmath installed, run the following from the repository root.

```python
from mpmath import mp
from wengold.learn.rh_agent import _SAMPLE

mp.dps = 32
for i, value in enumerate(_SAMPLE, 1):
    z = mp.zetazero(i)
    assert abs(mp.zeta(z)) < mp.mpf("1e-26")
    assert float(z.imag) == value
```

These are numerical consistency checks. The regression suite separately checks time ordering, baseline computations, objective stationarity, constant gaps, input validation and deterministic output.

```sh
python3 -m pytest -q tests/test_rh_agent.py
```

## Desktop results

![RH research panel with observed gaps, forecasts and error metrics](assets/wengold-rh.png)
