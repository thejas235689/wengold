"""Learn which unsigned power-sum test vectors are likely to overflow."""
from __future__ import annotations

import random

from .trees import DecisionTreeRegressor

WIDTHS = (8, 12, 16, 24, 32)


def evaluate(width, terms):
    """Exact reference model. The tuple order is A, x, B, y, C, z."""
    a, x, b, y, c, z = terms
    lhs, rhs = a**x + b**y, c**z
    mask = (1 << width) - 1
    return dict(terms=list(terms), lhs=lhs, rhs=rhs, lhs_word=lhs & mask,
                rhs_word=rhs & mask, overflow=max(lhs, rhs) > mask,
                alias=lhs != rhs and (lhs & mask) == (rhs & mask))


def _features(width, terms):
    # Approximate each power's bit requirement using the leading bit
    # and a linear interpolation of the fractional part of log2(base).
    margins = []
    for base, exponent in zip(terms[::2], terms[1::2]):
        shift = base.bit_length() - 1
        margins.append(exponent * (shift + base / (1 << shift) - 1) - width)
    a, b, c = margins
    return [max(margins), max(a, b), min(a, b), c]


def _vectors(rng, width, size, exclude=()):
    # Sample around the overflow boundary. Keep all bases representable.
    seen = set(exclude)
    target_size = size + len(seen)
    while len(seen) < target_size:
        terms = []
        for _ in range(3):
            exponent = rng.randint(3, 7)
            limit = min((1 << width) - 1, int(1.25 * 2 ** (width / exponent)))
            terms.extend((rng.randint(1, limit), exponent))
        key = tuple(terms)
        if key not in seen:
            seen.add(key)
            yield key


def run(width=8, seed=0):
    if width not in WIDTHS:
        raise ValueError(f"choose a word width from {WIDTHS}")
    rng = random.Random(seed)
    train_widths = list(range(7, 34, 2))
    # Directed wrap and exact equality controls stay outside the metrics.
    controls = [(2, width, 2, 3, 2, 3), (2, 3, 2, 3, 2, 4)]
    train = [(w, t) for w in train_widths for t in _vectors(rng, w, 80)]
    tree = DecisionTreeRegressor(max_depth=5, min_samples_leaf=6, seed=seed)
    tree.fit([_features(w, t) for w, t in train],
             [float(evaluate(w, t)["overflow"]) for w, t in train])
    test = list(_vectors(rng, width, 256, controls))
    features = [_features(width, t) for t in test]
    scores = tree.predict(features)
    rows = [dict(evaluate(width, t), score=s) for t, s in zip(test, scores)]
    truth = [r["overflow"] for r in rows]
    # If the lower bound on any single term already overflows, the sum or
    # the comparison operand must overflow too. The converse need not hold.
    baseline = [any(e * (b.bit_length() - 1) >= width
                    for b, e in zip(t[::2], t[1::2])) for t in test]

    def measure(predicted):
        fn = sum(t and not p for p, t in zip(predicted, truth))
        fp = sum(p and not t for p, t in zip(predicted, truth))
        return dict(accuracy=1 - (fn + fp) / len(truth), false_negatives=fn,
                    false_positives=fp, true_positives=sum(truth) - fn)

    metrics = measure([s >= 0.5 for s in scores])
    reference = measure([f[0] >= 0 for f in features])
    # Include positive, uncertain and negative predictions for replay.
    ranked = sorted(rows, key=lambda r: -r["score"])
    selected = ranked[:4] + sorted(rows, key=lambda r: abs(r["score"] - 0.5))[:4] + ranked[-4:]
    vectors = [dict(evaluate(width, t), score=None) for t in controls]
    seen = set(controls)
    for row in selected:
        if tuple(row["terms"]) not in seen:
            seen.add(tuple(row["terms"]))
            vectors.append(row)
    return {
        "agent": "Beal · unsigned overflow", "width": width, "seed": seed,
        "train_widths": train_widths, "train_size": len(train), "test_size": len(test),
        "metrics": metrics, "lower_bound": measure(baseline), "threshold": reference,
        "vectors": vectors,
        "summary": (f"{width}-bit holdout     {metrics['accuracy']:.1%} tree accuracy     "
                    f"{reference['accuracy']:.1%} fixed threshold     "
                    f"{metrics['false_negatives']} missed overflows in {len(test)} cases"),
        "scope": ("Synthetic power sums. Exact integers supply all expected values. "
                  "An equality after truncation can be false at full precision."),
    }
