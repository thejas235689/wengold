import pytest

from wengold.groebner import groebner_basis


def test_groebner_basis_simple_linear_ideal():
    # <x + y, y^2 - 1> over F_5; lex x > y gives x + y, y^2 - 1.
    result = groebner_basis(
        [{(1, 0): 1, (0, 1): 1}, {(0, 2): 1, (0, 0): -1}],
        ["x", "y"], 5)
    assert result["status"] == "EXACT_GROEBNER_BASIS_OVER_FINITE_FIELD"
    assert len(result["basis"]) == 2
    assert result["processed_pairs"] >= 1


def test_zero_coefficients_are_removed():
    result = groebner_basis([{(1,): 5, (0,): 1}], ["x"], 5)
    assert result["basis"] == [[{"exponents": [0], "coefficient": 1}]]


def test_rejects_composite_modulus():
    with pytest.raises(ValueError, match="prime"):
        groebner_basis([{(1,): 1}], ["x"], 9)


def test_rejects_bad_exponent_shape():
    with pytest.raises(ValueError, match="exponent"):
        groebner_basis([{(1, 2): 1}], ["x"], 5)


def test_pair_budget_is_enforced():
    with pytest.raises(ValueError, match="pair limit"):
        groebner_basis(
            [{(2, 0): 1, (0, 1): 1}, {(1, 1): 1, (0, 0): 1}],
            ["x", "y"], 7, max_pairs=0)
