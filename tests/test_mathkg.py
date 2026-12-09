"""A mathematical knowledge graph from LaTeX and PDFs.

The graph records what a document *states* and what those statements rest on.
It never records that a statement is true — a proof environment means a proof was
written down, not that it is correct. These tests pin that distinction, plus the
accounting that makes the numbers trustworthy.
"""
from pathlib import Path

import pytest

from wengold.mathkg import (MathGraph, build_graph, extract_definitions,
                            extract_equations, extract_text, extract_theorems,
                            link_mathematical_relationships)

PAPER = r"""
\newtheorem{theorem}{Theorem}
\begin{definition}\label{def:zeta}
The \emph{zeta function} is $\zeta(s) = \sum n^{-s}$.
\end{definition}

\begin{lemma}\label{lem:analytic}
The zeta function extends meromorphically, by \ref{def:zeta}.
\end{lemma}

\begin{theorem}\label{thm:main}
Every zero lies in the strip, and by \ref{lem:missing} has real part $\tfrac12$.
\end{theorem}

\begin{proof}
Assume $\sigma > 1$. Then \ref{def:zeta} converges.
\end{proof}

\begin{equation}\label{eq:functional}
\zeta(s) = \chi(s) \zeta(1-s)
\end{equation}

See \cite{riemann1859}.
"""


@pytest.fixture()
def tex(tmp_path):
    p = tmp_path / "paper.tex"
    p.write_text(PAPER)
    return p


# -- the extractors --------------------------------------------------------
def test_theorems_include_lemmas_and_carry_their_labels(tex):
    nodes = extract_theorems(extract_text(tex), "paper.tex")
    labels = {n.label for n in nodes}
    assert "thm:main" in labels
    assert "lem:analytic" in labels


def test_definitions_are_separated_from_theorems(tex):
    defs = extract_definitions(extract_text(tex), "paper.tex")
    assert len(defs) == 1
    assert defs[0].kind == "definition"
    assert defs[0].label == "def:zeta"


def test_equations_are_extracted_with_labels(tex):
    eqs = extract_equations(extract_text(tex), "paper.tex")
    assert len(eqs) == 1
    assert eqs[0].label == "eq:functional"


# -- the distinction the whole module exists for ---------------------------
def test_a_proof_is_recorded_as_present_not_as_valid(tex):
    nodes = extract_theorems(extract_text(tex), "paper.tex")
    by_label = {n.label: n for n in nodes}
    assert by_label["thm:main"].has_proof is True
    # and nothing in the API claims correctness
    assert not hasattr(by_label["thm:main"], "proved")


def test_a_missing_reference_is_reported_not_dropped(tex):
    g = build_graph([tex])
    labels = [label for _src, label, _why in g.unresolved_refs]
    assert "lem:missing" in labels, g.unresolved_refs


def test_a_resolved_reference_points_at_the_real_node(tex):
    g = build_graph([tex])
    refs = [(e.src, e.dst) for e in g.edges if e.kind == "refers_to"]
    # labels contain colons, so `split(":")[-1]` would truncate them — compare
    # with endswith instead
    assert any(src.endswith("lem:analytic") and dst.endswith("def:zeta")
               for src, dst in refs), refs


# -- variables are symbols, not English ------------------------------------
def test_english_words_are_not_variables(tex):
    g = build_graph([tex])
    names = {n.label for n in g.nodes.values() if n.kind == "variable"}
    for word in ("the", "function", "every", "lies", "part", "strip"):
        assert word not in names, f"{word!r} is not a symbol: {sorted(names)}"


def test_real_symbols_are_found(tex):
    g = build_graph([tex])
    names = {n.label for n in g.nodes.values() if n.kind == "variable"}
    assert "s" in names, names


# -- the accounting --------------------------------------------------------
def test_a_file_that_yields_nothing_says_so(tmp_path):
    """Silence is the worst outcome: it is indistinguishable from an empty file."""
    p = tmp_path / "plain.tex"
    p.write_text("This document contains no mathematics at all.\n" * 20)
    g = build_graph([p])
    assert len(g.nodes) == 0
    assert any("no theorem, definition or equation" in n for n in g.notes), g.notes


def test_an_unreadable_extension_is_reported(tmp_path):
    p = tmp_path / "data.xyz"
    p.write_text("x")
    g = build_graph([p])
    assert any("not a format this reads" in n for n in g.notes), g.notes


def test_a_missing_file_is_reported(tmp_path):
    g = build_graph([tmp_path / "nope.tex"])
    assert any("does not exist" in n for n in g.notes), g.notes


def test_citations_become_paper_nodes(tex):
    g = build_graph([tex])
    assert "paper:riemann1859" in g.nodes


def test_the_summary_counts_every_kind(tex):
    s = build_graph([tex]).summary()
    assert s["nodes"] > 0
    assert s["by_kind"].get("theorem") == 1
    assert s["by_kind"].get("lemma") == 1
    assert s["by_kind"].get("definition") == 1


def test_the_graph_serialises_to_json(tex):
    import json
    g = build_graph([tex])
    data = json.loads(g.to_json())
    assert data["summary"]["nodes"] == len(g.nodes)
    assert isinstance(data["unresolved_refs"], list)


def test_linking_is_idempotent(tex):
    """Running the linker twice must not duplicate edges."""
    g = MathGraph()
    text = extract_text(tex)
    defs = extract_definitions(text, "paper.tex")
    eqs = extract_equations(text, "paper.tex")
    thms = extract_theorems(text, "paper.tex")
    for n in [*defs, *eqs, *thms]:
        g.add(n)
    link_mathematical_relationships(g, defs, eqs, thms, text=text, source="paper.tex")
    first = len(g.edges)
    link_mathematical_relationships(g, defs, eqs, thms, text=text, source="paper.tex")
    assert len(g.edges) == first
