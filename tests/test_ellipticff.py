"""Tests for finite-field elliptic curve arithmetic."""
import pytest

from wengold.ellipticff import (
    analyse_elliptic_curve,
    point_add,
    scalar_multiply,
)


def test_counts_points_on_small_curve_over_five():
    report = analyse_elliptic_curve(5, 0, 1)
    assert report["affine_point_count"] == 5
    assert report["group_order_including_infinity"] == 6
    assert report["discriminant_nonzero"] is True
    assert report["hasse_integer_interval"][0] <= 6 <= report["hasse_integer_interval"][1]


def test_point_addition_identity_inverse_and_doubling():
    point = (0, 1)
    assert point_add(None, point, 0, 5) == point
    assert point_add(point, None, 0, 5) == point
    assert point_add(point, (0, 4), 0, 5) is None
    assert point_add(point, point, 0, 5) == (0, 4)


def test_scalar_multiplication_and_negative_scalar():
    point = (0, 1)
    assert scalar_multiply(0, point, 0, 5) is None
    assert scalar_multiply(1, point, 0, 5) == point
    assert scalar_multiply(2, point, 0, 5) == (0, 4)
    assert scalar_multiply(3, point, 0, 5) is None
    assert scalar_multiply(-1, point, 0, 5) == (0, 4)


def test_sample_point_order_is_reported():
    report = analyse_elliptic_curve(5, 0, 1, sample_points=1)
    assert report["sample_point_orders"] == [
        {"point": [0, 1], "point_order": 3}
    ]


def test_rejects_composite_field_modulus():
    with pytest.raises(ValueError, match="must be prime"):
        analyse_elliptic_curve(9, 1, 1)


def test_rejects_characteristic_two_or_three():
    with pytest.raises(ValueError, match="characteristic greater than 3"):
        analyse_elliptic_curve(3, 1, 1)


def test_rejects_singular_curve():
    with pytest.raises(ValueError, match="singular"):
        analyse_elliptic_curve(5, 0, 0)


def test_field_size_has_safety_cap():
    with pytest.raises(ValueError, match="safety cap"):
        analyse_elliptic_curve(10007, 1, 1, max_field=10000)


def test_result_is_not_misrepresented_as_rational_points():
    report = analyse_elliptic_curve(5, 0, 1)
    assert report["status"] == (
        "EXACT_FINITE_FIELD_COMPUTATION_NOT_RATIONAL_POINT_PROOF"
    )
    assert "not over Q" in report["limitations"][0]


def test_infinity_under_all_scalar_signs():
    from wengold.ellipticff import scalar_multiply
    assert scalar_multiply(-1, None, 1, 5) is None
    assert scalar_multiply(-100, None, 1, 5) is None
    assert scalar_multiply(0, None, 1, 5) is None
    assert scalar_multiply(7, None, 1, 5) is None
