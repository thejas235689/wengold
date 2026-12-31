"""Exact elliptic-curve arithmetic over small prime fields.

Curves use the short Weierstrass form y^2 = x^3 + a*x + b over F_p.
This module enumerates F_p-rational points and implements the group law.
It does not compute rational points over Q or prove Mordell-Weil statements.
"""
from __future__ import annotations

from math import isqrt

DEFAULT_MAX_FIELD = 10_000


def _is_prime(n: int) -> bool:
    if n < 2:
        return False
    if n % 2 == 0:
        return n == 2
    for divisor in range(3, isqrt(n) + 1, 2):
        if n % divisor == 0:
            return False
    return True


def _validate_curve(p: int, a: int, b: int,
                    max_field: int = DEFAULT_MAX_FIELD) -> tuple[int, int]:
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (p, a, b)):
        raise TypeError("p, a and b must be integers")
    if p > max_field:
        raise ValueError(f"field size exceeds safety cap ({max_field:,})")
    if not _is_prime(p):
        raise ValueError("field modulus p must be prime")
    if p <= 3:
        raise ValueError("short Weierstrass form requires characteristic greater than 3")
    a %= p
    b %= p
    if (4 * pow(a, 3, p) + 27 * pow(b, 2, p)) % p == 0:
        raise ValueError("singular curve: discriminant is zero modulo p")
    return a, b


def point_add(P: tuple[int, int] | None,
              Q: tuple[int, int] | None,
              a: int, p: int) -> tuple[int, int] | None:
    """Add two curve points; None represents the point at infinity."""
    if P is None:
        return Q
    if Q is None:
        return P
    x1, y1 = P
    x2, y2 = Q
    if x1 == x2 and (y1 + y2) % p == 0:
        return None
    if P != Q:
        denominator = (x2 - x1) % p
        slope = ((y2 - y1) * pow(denominator, -1, p)) % p
    else:
        if y1 % p == 0:
            return None
        denominator = (2 * y1) % p
        slope = ((3 * x1 * x1 + a) * pow(denominator, -1, p)) % p
    x3 = (slope * slope - x1 - x2) % p
    y3 = (slope * (x1 - x3) - y1) % p
    return x3, y3


def scalar_multiply(k: int, P: tuple[int, int] | None,
                    a: int, p: int) -> tuple[int, int] | None:
    """Compute k*P with double-and-add; negative scalars are supported."""
    if isinstance(k, bool) or not isinstance(k, int):
        raise TypeError("scalar k must be an integer")
    # Infinity is the identity for every scalar, including negatives.
    # Right-shifting a negative Python integer never reaches zero.
    if P is None:
        return None
    if k < 0:
        P = (P[0], (-P[1]) % p)
        k = -k
    result = None
    addend = P
    while k:
        if k & 1:
            result = point_add(result, addend, a, p)
        addend = point_add(addend, addend, a, p)
        k >>= 1
    return result


def analyse_elliptic_curve(p: int, a: int, b: int,
                           *, sample_points: int = 8,
                           max_field: int = DEFAULT_MAX_FIELD) -> dict:
    """Enumerate E(F_p), count points, and calculate sample point orders."""
    a, b = _validate_curve(p, a, b, max_field)
    if isinstance(sample_points, bool) or not isinstance(sample_points, int):
        raise TypeError("sample_points must be an integer")
    if not 0 <= sample_points <= 100:
        raise ValueError("sample_points must be between 0 and 100")

    roots: dict[int, list[int]] = {}
    for y in range(p):
        roots.setdefault((y * y) % p, []).append(y)

    points = [
        (x, y)
        for x in range(p)
        for y in roots.get((x * x * x + a * x + b) % p, [])
    ]
    points.sort()
    group_order = len(points) + 1  # include the point at infinity

    samples = []
    for point in points[:sample_points]:
        current = None
        order = 0
        # Lagrange's theorem guarantees order divides the finite group order.
        for order in range(1, group_order + 1):
            current = point_add(current, point, a, p)
            if current is None:
                break
        samples.append({"point": list(point), "point_order": order})

    return {
        "curve": {"form": "y^2 = x^3 + a*x + b", "a": a, "b": b, "field": f"F_{p}"},
        "discriminant_nonzero": True,
        "affine_point_count": len(points),
        "group_order_including_infinity": group_order,
        "hasse_integer_interval": [p + 1 - isqrt(4 * p), p + 1 + isqrt(4 * p)],
        "sample_point_orders": samples,
        "status": "EXACT_FINITE_FIELD_COMPUTATION_NOT_RATIONAL_POINT_PROOF",
        "limitations": [
            "Points are enumerated over the finite field F_p, not over Q.",
            "Sample point orders are computed only for the selected first points.",
            "Finite-field results do not establish rational-point results over Q.",
        ],
    }
