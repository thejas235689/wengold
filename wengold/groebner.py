"""Small exact Gröbner-basis engine over prime fields.

Polynomials are sparse dictionaries from exponent tuples to coefficients in F_p.
The implementation uses lexicographic monomial order and Buchberger's algorithm.
It is a bounded research/education engine, not a replacement for Singular,
Macaulay2, SageMath or a certified large-scale computer algebra system.
"""
from __future__ import annotations

from math import isqrt
from typing import Mapping

DEFAULT_MAX_TERMS = 20_000
DEFAULT_MAX_PAIRS = 20_000
MAX_MODULUS = 1_000_000
MAX_REDUCTION_STEPS = 100_000


def _prime(p: int) -> bool:
    if p < 2:
        return False
    if p % 2 == 0:
        return p == 2
    return all(p % d for d in range(3, isqrt(p) + 1, 2))


def _monomial_key(m: tuple[int, ...]) -> tuple[int, ...]:
    # Lex order: compare exponents from the first declared variable onward.
    return m


def _clean(poly: Mapping[tuple[int, ...], int], p: int) -> dict[tuple[int, ...], int]:
    out = {}
    for monomial, coefficient in poly.items():
        c = coefficient % p
        if c:
            out[tuple(monomial)] = c
    return out


def _leading(poly: dict[tuple[int, ...], int]):
    m = max(poly, key=_monomial_key)
    return m, poly[m]


def _monomial_divides(a: tuple[int, ...], b: tuple[int, ...]) -> bool:
    return all(x <= y for x, y in zip(a, b))


def _monomial_lcm(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[int, ...]:
    return tuple(max(x, y) for x, y in zip(a, b))


def _multiply_monomial(poly, monomial, coefficient, p):
    out = {}
    for m, c in poly.items():
        target = tuple(x + y for x, y in zip(m, monomial))
        value = (c * coefficient) % p
        out[target] = (out.get(target, 0) + value) % p
        if not out[target]:
            del out[target]
    return out


def _subtract(a, b, p):
    out = dict(a)
    for m, c in b.items():
        out[m] = (out.get(m, 0) - c) % p
        if not out[m]:
            del out[m]
    return out


def _normal_form(poly, basis, p, max_terms):
    work = dict(poly)
    remainder = {}
    steps = 0
    while work:
        steps += 1
        if steps > MAX_REDUCTION_STEPS:
            raise ValueError(f"polynomial reduction step limit exceeded ({MAX_REDUCTION_STEPS})")
        lm, lc = _leading(work)
        reduced = False
        for divisor in basis:
            if not divisor:
                continue
            dm, dc = _leading(divisor)
            if _monomial_divides(dm, lm):
                quotient = tuple(x - y for x, y in zip(lm, dm))
                factor = lc * pow(dc, -1, p) % p
                work = _subtract(
                    work, _multiply_monomial(divisor, quotient, factor, p), p)
                reduced = True
                break
        if not reduced:
            remainder[lm] = lc
            del work[lm]
        if len(work) + len(remainder) > max_terms:
            raise ValueError(f"polynomial term limit exceeded ({max_terms})")
    return remainder


def _s_polynomial(f, g, p):
    fm, fc = _leading(f)
    gm, gc = _leading(g)
    lcm = _monomial_lcm(fm, gm)
    fq = tuple(x - y for x, y in zip(lcm, fm))
    gq = tuple(x - y for x, y in zip(lcm, gm))
    left = _multiply_monomial(f, fq, pow(fc, -1, p), p)
    right = _multiply_monomial(g, gq, pow(gc, -1, p), p)
    return _subtract(left, right, p)


def groebner_basis(generators: list[dict[tuple[int, ...], int]],
                   variables: list[str], p: int, *,
                   max_terms: int = DEFAULT_MAX_TERMS,
                   max_pairs: int = DEFAULT_MAX_PAIRS) -> dict:
    """Compute a reduced-ish Groebner basis over F_p using lex order."""
    if not isinstance(p, int) or isinstance(p, bool):
        raise TypeError("p must be an integer")
    if p > MAX_MODULUS:
        raise ValueError(f"coefficient modulus exceeds safety cap ({MAX_MODULUS})")
    if type(max_terms) is not int or max_terms < 1 or type(max_pairs) is not int or max_pairs < 0:
        raise ValueError("max_terms must be positive and max_pairs nonnegative integers")
    if not _prime(p):
        raise ValueError("coefficient modulus p must be prime")
    if not variables or len(set(variables)) != len(variables):
        raise ValueError("provide distinct variable names")
    if any(not isinstance(v, str) or not v.isidentifier() for v in variables):
        raise ValueError("variable names must be valid identifiers")
    if not isinstance(generators, list):
        raise TypeError("generators must be a list of sparse polynomials")
    n = len(variables)
    basis = []
    for poly in generators:
        if not isinstance(poly, dict):
            raise TypeError("each polynomial must be a sparse dictionary")
        cleaned = {}
        for monomial, coefficient in poly.items():
            if (not isinstance(monomial, tuple) or len(monomial) != n
                    or any(isinstance(e, bool) or not isinstance(e, int) or e < 0
                           for e in monomial)):
                raise ValueError("monomials must be nonnegative exponent tuples matching variables")
            if isinstance(coefficient, bool) or not isinstance(coefficient, int):
                raise TypeError("coefficients must be integers")
            cleaned[monomial] = coefficient
        cleaned = _clean(cleaned, p)
        if cleaned:
            reduced = _normal_form(cleaned, basis, p, max_terms)
            if reduced:
                basis.append(reduced)
                if len(basis) > max_terms:
                    raise ValueError("Groebner basis size limit exceeded")
    if len(basis) * (len(basis) - 1) // 2 > max_pairs:
        raise ValueError(f"Buchberger pair limit exceeded ({max_pairs})")
    pairs = [(i, j) for i in range(len(basis)) for j in range(i)]
    processed = 0
    while pairs:
        if processed >= max_pairs:
            raise ValueError(f"Buchberger pair limit exceeded ({max_pairs})")
        i, j = pairs.pop(0)
        processed += 1
        s = _s_polynomial(basis[i], basis[j], p)
        r = _normal_form(s, basis, p, max_terms)
        if r:
            k = len(basis)
            basis.append(r)
            if processed + len(pairs) + k > max_pairs:
                raise ValueError(f"Buchberger pair limit exceeded ({max_pairs})")
            pairs.extend((k, q) for q in range(k))
            if len(basis) > max_terms:
                raise ValueError("Groebner basis size limit exceeded")
    # Remove redundant leading monomials, then reduce each polynomial by the others.
    minimal = []
    for i, poly in enumerate(basis):
        lm, _ = _leading(poly)
        if not any(i != j and _monomial_divides(_leading(other)[0], lm)
                   for j, other in enumerate(basis)):
            minimal.append(poly)
    reduced = []
    for i, poly in enumerate(minimal):
        others = minimal[:i] + minimal[i + 1:]
        reduced.append(_normal_form(poly, others, p, max_terms))
    def render(poly):
        return [{"exponents": list(m), "coefficient": c}
                for m, c in sorted(poly.items(), key=lambda item: item[0], reverse=True)]
    return {
        "field": f"F_{p}",
        "variables": list(variables),
        "monomial_order": "lexicographic",
        "basis": [render(poly) for poly in reduced if poly],
        "generator_count": len(generators),
        "processed_pairs": processed,
        "status": "EXACT_GROEBNER_BASIS_OVER_FINITE_FIELD",
        "limitations": [
            "Exact only over the specified prime field and lexicographic order.",
            "No claim about rational or integer coefficient ideals.",
            "Resource limits can stop computation before completion.",
            "This bounded implementation is not independently certified against a CAS corpus.",
        ],
    }
