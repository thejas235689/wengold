"""Assumptions a learned result rests on.

GRH is unproven. The point of this module is that a result citing it is
CONDITIONAL and says so — and that refuting the premise invalidates the result
immediately, with no window in which it looks merely "probably fine".
"""
import pytest

from wengold.learn.assumptions import (KNOWN_ASSUMPTIONS, REFUTED, UNPROVEN,
                                       Assumption, AssumptionSet, ResultStatus,
                                       assumption, conditional_result)


# -- an assumption can never become a theorem ------------------------------
def test_proved_is_not_an_available_status():
    with pytest.raises(ValueError):
        Assumption(id="X", statement="y", status="PROVED")


def test_the_known_assumptions_are_all_unproven():
    for a in KNOWN_ASSUMPTIONS.values():
        assert a.status == UNPROVEN, f"{a.id} is marked {a.status}"


def test_grh_is_present_and_unproven():
    g = assumption("GRH")
    assert g.status == UNPROVEN
    assert "Riemann" in g.statement


# -- a result is only VALID when it rests on nothing -----------------------
def test_a_result_with_no_assumption_is_valid():
    assert conditional_result("m").status == ResultStatus.VALID


def test_a_result_citing_grh_is_conditional():
    s = conditional_result("m", "GRH")
    assert s.status == ResultStatus.CONDITIONAL
    assert "GRH" in s.describe()


def test_conditional_is_not_valid():
    """The distinction that stops a conditional theorem being quoted plainly."""
    assert conditional_result("m", "GRH").status != ResultStatus.VALID


# -- refutation propagates -------------------------------------------------
def test_refuting_an_assumption_invalidates_the_result():
    s = conditional_result("m", "GRH")
    assert s.status == ResultStatus.CONDITIONAL
    s.refute("GRH")
    assert s.status == ResultStatus.INVALIDATED


def test_refuting_something_not_cited_changes_nothing():
    s = conditional_result("m", "GRH")
    assert s.refute("RH") == []
    assert s.status == ResultStatus.CONDITIONAL


def test_the_status_is_derived_not_stored():
    """A stored status can go stale; a derived one cannot."""
    s = conditional_result("m", "GRH")
    before = s.status
    s.refute("GRH")
    assert before != s.status


# -- unknown premises are refused ------------------------------------------
def test_an_unknown_assumption_is_refused():
    with pytest.raises(KeyError):
        assumption("MADE_UP_HYPOTHESIS")


def test_lookup_is_case_insensitive():
    assert assumption("grh").id == "GRH"


def test_duplicates_are_collapsed():
    s = AssumptionSet(result_id="m")
    s.add("GRH").add("GRH").add("grh")
    assert len(s.assumptions) == 1


def test_the_json_form_reports_the_status():
    s = conditional_result("m", "GRH")
    j = s.to_json()
    assert j["status"] == ResultStatus.CONDITIONAL
    assert j["assumptions"][0]["id"] == "GRH"
