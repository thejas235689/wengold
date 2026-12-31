"""Tests for exact, held-out mathematical pattern discovery."""
import pytest

from wengold.mathdiscover import analyse_sequence, discover_polynomial_patterns


def test_discovers_linear_sequence_and_checks_entire_held_out_suffix():
    result = discover_polynomial_patterns([2, 5, 8, 11, 14])
    assert len(result) == 1
    assert result[0].degree == 1
    assert result[0].training_terms == 2
    assert result[0].validation_terms == 3
    assert result[0].validation_predictions == (8, 11, 14)
    assert result[0].validation_actuals == (8, 11, 14)
    assert result[0].status == "PATTERN_MATCH_NOT_PROOF"


def test_discovers_quadratic_sequence_exactly():
    result = discover_polynomial_patterns([1, 4, 9, 16, 25, 36])
    assert len(result) == 1
    assert result[0].degree == 2
    assert result[0].validation_predictions == (16, 25, 36)


def test_rejects_candidate_that_fits_only_training_prefix():
    assert discover_polynomial_patterns([0, 1, 4, 9, 17, 25], max_degree=2) == []


def test_report_never_claims_a_theorem():
    report = analyse_sequence([1, 2, 4, 8, 16, 32])
    assert report["status"] == "NO_PATTERN_FOUND_IN_SEARCHED_FAMILY"
    assert "cannot establish" in report["limitations"][0]


def test_requires_integer_terms():
    with pytest.raises(TypeError):
        discover_polynomial_patterns([1, 2, 3.5, 4])


def test_requires_enough_terms_for_held_out_validation():
    with pytest.raises(ValueError):
        discover_polynomial_patterns([1, 2])


def test_exactly_two_validation_terms_and_first_suffix_mismatch():
    result = discover_polynomial_patterns([2, 5, 8, 11])
    assert result[0].validation_predictions == (8, 11)
    assert discover_polynomial_patterns([2, 5, 9, 11, 14], max_degree=1) == []
