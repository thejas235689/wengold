"""Exact, bounded pattern discovery for finite integer sequences.

A match is evidence about the supplied finite prefix, never a proof of an
infinite-sequence identity. Fits Newton's forward-difference polynomial on a
prefix and requires exact agreement on at least two held-out terms.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from fractions import Fraction
from math import comb
from typing import Iterable


@dataclass(frozen=True)
class SequenceCandidate:
    degree: int
    newton_coefficients: tuple[str, ...]
    training_terms: int
    validation_terms: int
    validation_predictions: tuple[int, ...]
    validation_actuals: tuple[int, ...]
    status: str = "PATTERN_MATCH_NOT_PROOF"
    formula: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _difference_coefficients(values: list[int], degree: int) -> list[Fraction]:
    """Return forward differences at index zero using exact arithmetic."""
    row = [Fraction(v) for v in values[: degree + 1]]
    coefficients: list[Fraction] = []
    for _ in range(degree + 1):
        coefficients.append(row[0])
        row = [row[i + 1] - row[i] for i in range(len(row) - 1)]
    return coefficients


def _evaluate_newton(coefficients: list[Fraction], x: int) -> Fraction:
    """Evaluate the Newton series exactly."""
    return sum((c * comb(x, k) for k, c in enumerate(coefficients)),
               start=Fraction(0))


def _format_fraction(value: Fraction) -> str:
    return str(value.numerator) if value.denominator == 1 else str(value)


def _format_formula(coefficients: list[Fraction]) -> str:
    terms = []
    for k, coefficient in enumerate(coefficients):
        if coefficient == 0:
            continue
        factor = "1" if k == 0 else ("n" if k == 1 else f"C(n,{k})")
        terms.append(f"({_format_fraction(coefficient)})*{factor}")
    return " + ".join(terms) if terms else "0"


def discover_polynomial_patterns(
    values: Iterable[int],
    *,
    max_degree: int = 5,
    min_validation_terms: int = 2,
) -> list[SequenceCandidate]:
    """Find the lowest-degree exact polynomial matching a held-out suffix.

    Terms are equally spaced and indexed from n=0. For degree d, the first
    d+1 values fit the candidate; subsequent values are held out.
    """
    sequence = list(values)
    if len(sequence) < 3:
        raise ValueError("provide at least three sequence terms")
    if any(isinstance(v, bool) or not isinstance(v, int) for v in sequence):
        raise TypeError("sequence terms must be integers")
    if max_degree < 0:
        raise ValueError("max_degree must be non-negative")
    if min_validation_terms < 1:
        raise ValueError("min_validation_terms must be at least one")

    upper = min(max_degree, len(sequence) - min_validation_terms - 1)
    for degree in range(upper + 1):
        train_count = degree + 1
        coefficients = _difference_coefficients(sequence, degree)
        actuals = sequence[train_count:]
        predictions = [
            _evaluate_newton(coefficients, n)
            for n in range(train_count, len(sequence))
        ]
        if all(p.denominator == 1 for p in predictions) and [
            p.numerator for p in predictions
        ] == actuals:
            return [SequenceCandidate(
                degree=degree,
                newton_coefficients=tuple(_format_fraction(c) for c in coefficients),
                training_terms=train_count,
                validation_terms=len(actuals),
                validation_predictions=tuple(p.numerator for p in predictions),
                validation_actuals=tuple(actuals),
                formula=_format_formula(coefficients),
            )]
    return []


def analyse_sequence(values: Iterable[int], *, max_degree: int = 5) -> dict:
    """Return an auditable report with explicit search limits and status."""
    sequence = list(values)
    candidates = discover_polynomial_patterns(sequence, max_degree=max_degree)
    return {
        "input_terms": sequence,
        "indexing": "n starts at 0; equally spaced terms",
        "search": {
            "family": "integer-valued Newton forward-difference polynomials",
            "max_degree": max_degree,
            "validation_policy": "exact agreement on at least two held-out terms",
        },
        "status": "PATTERN_MATCH_NOT_PROOF" if candidates
                  else "NO_PATTERN_FOUND_IN_SEARCHED_FAMILY",
        "candidates": [candidate.to_dict() for candidate in candidates],
        "limitations": [
            "A finite prefix cannot establish an infinite-sequence theorem.",
            "Only equally spaced integer-indexed polynomial patterns are searched.",
            "No result is labelled proved; a separate formal proof is required.",
        ],
    }
