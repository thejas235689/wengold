"""Tests for bounded prime and prime-gap exploration."""
import pytest

from wengold.primepatterns import analyse_primes, primes_up_to


def test_sieve_returns_primes_through_inclusive_limit():
    assert primes_up_to(20) == [2, 3, 5, 7, 11, 13, 17, 19]


def test_prime_report_counts_and_reports_known_small_constellations():
    report = analyse_primes(20)
    assert report["prime_count"] == 8
    assert report["prime_gaps"]["maximum_observed_gap"] == 4
    assert [3, 5] in report["constellations"]["twin_prime_pairs"]
    assert 2 in report["constellations"]["sophie_germain_primes"]
    assert 5 in report["constellations"]["safe_primes"]


def test_limit_below_two_has_empty_prime_result():
    report = analyse_primes(1)
    assert report["prime_count"] == 0
    assert report["prime_gaps"]["maximum_observed_gap"] is None


def test_limit_must_be_integer():
    with pytest.raises(TypeError):
        primes_up_to(10.5)


def test_limit_has_a_resource_safety_cap():
    with pytest.raises(ValueError, match="safety cap"):
        primes_up_to(100, max_limit=50)


def test_report_never_claims_an_infinite_theorem():
    report = analyse_primes(100)
    assert report["status"] == "FINITE_COMPUTATIONAL_OBSERVATION_NOT_PROOF"
    assert "do not prove" in report["limitations"][1]
