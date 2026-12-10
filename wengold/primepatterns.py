"""Bounded prime and prime-gap exploration.

This module reports finite computational observations only. It does not infer
prime-distribution theorems, asymptotic laws, or unproved conjectures.
"""
from __future__ import annotations

from math import isqrt

DEFAULT_MAX_LIMIT = 5_000_000


def primes_up_to(limit: int, *, max_limit: int = DEFAULT_MAX_LIMIT) -> list[int]:
    """Return all primes <= limit using a bytearray sieve with an explicit cap."""
    if isinstance(limit, bool) or not isinstance(limit, int):
        raise TypeError("limit must be an integer")
    if limit < 2:
        return []
    if limit > max_limit:
        raise ValueError(f"limit exceeds safety cap ({max_limit:,})")
    sieve = bytearray(b"\x01") * (limit + 1)
    sieve[0:2] = b"\x00\x00"
    for p in range(2, isqrt(limit) + 1):
        if sieve[p]:
            start = p * p
            count = ((limit - start) // p) + 1
            sieve[start:limit + 1:p] = b"\x00" * count
    return [n for n, flag in enumerate(sieve) if flag]


def analyse_primes(limit: int, *, max_limit: int = DEFAULT_MAX_LIMIT) -> dict:
    """Summarise prime gaps and selected prime constellations up to limit."""
    primes = primes_up_to(limit, max_limit=max_limit)
    gaps = [b - a for a, b in zip(primes, primes[1:])]
    max_gap = max(gaps, default=None)
    max_gap_pairs = [
        [a, b] for a, b in zip(primes, primes[1:])
        if max_gap is not None and b - a == max_gap
    ]

    prime_set = set(primes)
    twin = [[p, p + 2] for p in primes if p + 2 in prime_set]
    cousin = [[p, p + 4] for p in primes if p + 4 in prime_set]
    sexy = [[p, p + 6] for p in primes if p + 6 in prime_set]
    sophie_germain = [p for p in primes if 2 * p + 1 in prime_set]
    safe_primes = [p for p in primes if p > 2 and (p - 1) // 2 in prime_set]

    return {
        "limit": limit,
        "prime_count": len(primes),
        "first_primes": primes[:25],
        "last_primes": primes[-25:],
        "prime_gaps": {
            "count": len(gaps),
            "maximum_observed_gap": max_gap,
            "maximum_gap_pairs": max_gap_pairs,
            "mean_observed_gap": (sum(gaps) / len(gaps)) if gaps else None,
            "histogram": {str(g): gaps.count(g) for g in sorted(set(gaps))},
        },
        "constellations": {
            "twin_prime_pairs": twin,
            "cousin_prime_pairs": cousin,
            "sexy_prime_pairs": sexy,
            "sophie_germain_primes": sophie_germain,
            "safe_primes": safe_primes,
        },
        "status": "FINITE_COMPUTATIONAL_OBSERVATION_NOT_PROOF",
        "limitations": [
            "All findings are restricted to primes <= limit.",
            "Observed gaps and constellations do not prove an infinite pattern.",
            "The mean gap is a finite-sample statistic, not an asymptotic theorem.",
        ],
    }
