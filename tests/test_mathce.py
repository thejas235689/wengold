"""Counterexample search — the falsifier half.

A conjecture generator with no falsifier is a text generator. These tests pin the
three outcomes, and above all the difference between "no counterexample found" and
"true" — the same distinction as `proved` vs `unknown` in the formal engine.
"""
import pytest

from wengold.mathce import (CANNOT_SEARCH, NO_COUNTEREXAMPLE, REFUTED,
                            search_counterexamples, summarise)
from wengold.mathconj import PATTERNS, Conjecture, generate_conjectures
from wengold.mathkg import build_graph

# Two independent defined_by edges are needed before a symmetry claim can be
# tested at all: with one edge there is nothing to generalise from, and the
# checker correctly reports CANNOT_SEARCH rather than inventing a verdict.
PAPER = r"""
\begin{definition}\label{def:a}
The alpha object is defined by $\alpha(s)$.
\end{definition}
\begin{definition}\label{def:g}
The gamma object is defined by $\gamma(s)$.
\end{definition}
\begin{lemma}\label{lem:b}
The alpha object extends, by \ref{def:a}, to $\beta$.
\end{lemma}
\begin{lemma}\label{lem:d}
The gamma object extends, by \ref{def:g}, to $\delta$.
\end{lemma}
\begin{theorem}\label{thm:c}
Every zero lies in the strip, by \ref{lem:b}, with part $\tfrac12$.
\end{theorem}
"""


@pytest.fixture()
def graph(tmp_path):
    p = tmp_path / "p.tex"
    p.write_text(PAPER)
    return build_graph([p])


def test_a_converse_with_one_directional_edges_is_refuted(graph):
    """The corpus itself shows defined_by is not symmetric."""
    conj = [c for c in generate_conjectures(PATTERNS, graph)
            if c.pattern == "converse"]
    assert conj, "expected converse conjectures"
    res = search_counterexamples(conj, graph)
    assert all(r.verdict == REFUTED for r in res), [r.verdict for r in res]
    assert all(r.witness for r in res), "a refutation needs a witness"


def test_no_counterexample_is_not_true(graph):
    """The surviving verdict must never read as a proof."""
    conj = generate_conjectures(PATTERNS, graph)
    res = search_counterexamples(conj, graph)
    survived = [r for r in res if r.verdict == NO_COUNTEREXAMPLE]
    for r in survived:
        assert r.scope, "a survival must report what was searched"
        assert r.checked > 0, "survival over zero cases is vacuous"
        assert r.verdict != REFUTED


def test_an_unfalsifiable_pattern_reports_cannot_search():
    """A pattern with no checker is untested, not verified."""
    bogus = Conjecture(statement="something profound", pattern="no-such-pattern",
                       premises=[])
    res = search_counterexamples([bogus], build_graph([]))
    assert res[0].verdict == CANNOT_SEARCH
    assert "untested" in res[0].reason


def test_a_failed_pattern_is_untestable():
    c = Conjecture(statement="<pattern x failed>", pattern="converse", premises=[],
                   note="PATTERN ERROR — this is not a conjecture")
    res = search_counterexamples([c], build_graph([]))
    assert res[0].verdict == CANNOT_SEARCH


def test_an_empty_corpus_cannot_refute_a_converse(graph):
    from wengold.mathkg import MathGraph
    conj = [c for c in generate_conjectures(PATTERNS, graph)
            if c.pattern == "converse"][:1]
    res = search_counterexamples(conj, MathGraph())
    assert res[0].verdict == CANNOT_SEARCH
    assert "fewer than two" in res[0].reason or "nothing" in res[0].reason


def test_the_summary_counts_every_verdict(graph):
    conj = generate_conjectures(PATTERNS, graph)
    sm = summarise(search_counterexamples(conj, graph))
    assert sm["total"] == len(conj)
    assert (sm[REFUTED] + sm[NO_COUNTEREXAMPLE] + sm[CANNOT_SEARCH]) == sm["total"]


def test_every_conjecture_gets_exactly_one_verdict(graph):
    conj = generate_conjectures(PATTERNS, graph)
    res = search_counterexamples(conj, graph)
    assert len(res) == len(conj)
    for r in res:
        assert r.verdict in (REFUTED, NO_COUNTEREXAMPLE, CANNOT_SEARCH)
