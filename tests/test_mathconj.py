"""Conjecture generation, and the constraints that make it auditable.

The dangerous property of this module is that it emits confident mathematical
text. These tests pin the things that stop that text from being mistaken for
knowledge: every conjecture is labelled, every conjecture traces to premises, and
"not already known" is scoped to the corpus.
"""
from pathlib import Path

import pytest

from wengold.mathconj import (Conjecture, PATTERNS, already_known,
                              generate_conjectures, generate_conjectures_report,
                              normalise)
from wengold.mathkg import build_graph

PAPER = r"""
\begin{definition}\label{def:zeta}
The \emph{zeta function} is $\zeta(s) = \sum n^{-s}$.
\end{definition}
\begin{lemma}\label{lem:analytic}
The zeta function extends meromorphically, by \ref{def:zeta}.
\end{lemma}
\begin{theorem}\label{thm:main}
Every zero lies in the critical strip and by \ref{lem:analytic} has part
$\tfrac12$.
\end{theorem}
\begin{equation}\label{eq:f}
\zeta(s) = \chi(s) \zeta(1-s)
\end{equation}
"""


@pytest.fixture()
def graph(tmp_path):
    p = tmp_path / "paper.tex"
    p.write_text(PAPER)
    return build_graph([p])


# -- the invariant ---------------------------------------------------------
def test_a_conjecture_can_never_be_labelled_proved():
    with pytest.raises(ValueError):
        Conjecture(statement="x", pattern="p", premises=[], status="PROVED")


def test_every_generated_statement_is_a_conjecture(graph):
    for c in generate_conjectures(PATTERNS, graph):
        assert c.status == "CONJECTURE", c


def test_every_conjecture_carries_its_premises(graph):
    for c in generate_conjectures(PATTERNS, graph):
        if c.note.startswith("PATTERN ERROR"):
            continue
        assert c.premises, f"no premises: {c.statement}"


def test_every_conjecture_names_the_pattern_that_made_it(graph):
    names = {p.name for p in PATTERNS}
    for c in generate_conjectures(PATTERNS, graph):
        assert c.pattern in names, c.pattern


# -- the duplicate filter must actually fire ------------------------------
def test_a_verbatim_restatement_is_rejected(graph):
    known, why = already_known(Conjecture(
        statement="The zeta function extends meromorphically by the zeta function",
        pattern="t", premises=[]), graph)
    assert known is True, why
    assert "overlap" in why


def test_a_novel_statement_is_kept(graph):
    known, why = already_known(Conjecture(
        statement="Every prime greater than two is the sum of two squares",
        pattern="t", premises=[]), graph)
    assert known is False, why
    # the reason must not claim the corpus is empty when it simply differs
    assert "no statements" not in why, why


def test_stop_words_do_not_make_two_statements_identical():
    a = normalise("the zero of the function")
    b = normalise("a function of the zero")
    assert a == b, "content words should match"
    assert "the" not in a


# -- the accounting --------------------------------------------------------
def test_the_report_counts_what_it_rejected(graph):
    rep = generate_conjectures_report(PATTERNS, graph)
    assert rep["proposed"] >= len(rep["conjectures"])
    assert len(rep["conjectures"]) + len(rep["rejected_as_known"]) == rep["proposed"]


def test_a_pattern_that_fires_on_nothing_is_named(graph):
    rep = generate_conjectures_report(PATTERNS, graph)
    for name in rep["patterns_with_no_input"]:
        assert rep["per_pattern"][name] == 0


def test_a_broken_pattern_does_not_take_the_run_down(graph):
    from wengold.mathconj import Pattern
    def boom(_g):
        raise RuntimeError("deliberate")
    rep = generate_conjectures_report([Pattern("boom", "fails", boom)], graph)
    assert len(rep["conjectures"]) == 1
    assert "PATTERN ERROR" in rep["conjectures"][0].note


def test_an_empty_graph_yields_no_conjectures():
    from wengold.mathkg import MathGraph
    rep = generate_conjectures_report(PATTERNS, MathGraph())
    assert rep["conjectures"] == []
    assert rep["proposed"] == 0
