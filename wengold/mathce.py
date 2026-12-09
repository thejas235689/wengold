"""Counterexample search for generated conjectures.

A conjecture generator with no falsifier is a text generator. This module is the
other half: given a conjecture and the corpus it came from, look for a case that
breaks it.

Three outcomes, and the third one is the whole point:

  * **REFUTED** — a witness was found. The conjecture is false, and the witness is
    returned so the claim can be checked rather than believed.
  * **NO_COUNTEREXAMPLE_FOUND** — the search ran and found nothing. This is *not*
    "true". It means "not refuted by what I searched", and the scope is reported
    with the result.
  * **CANNOT_SEARCH** — no checkable predicate could be derived from this
    conjecture. A pattern that produces prose instead of a predicate cannot be
    tested, and saying so is more useful than a vacuous "no counterexample".

The distinction between the last two matters more than anything else here. A tool
that reports "no counterexample found" for a statement it never actually tested is
doing the same thing as a solver that says "proved" about an empty goal.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .mathconj import Conjecture, normalise

__all__ = ["Counterexample", "Verdict", "search_counterexamples",
           "REFUTED", "NO_COUNTEREXAMPLE", "CANNOT_SEARCH"]

REFUTED = "REFUTED"
NO_COUNTEREXAMPLE = "NO_COUNTEREXAMPLE_FOUND"
CANNOT_SEARCH = "CANNOT_SEARCH"


@dataclass
class Counterexample:
    """A witness that a conjecture fails, plus what was actually searched."""

    conjecture: Conjecture
    verdict: str
    witness: str = ""              # the concrete case that breaks it
    scope: str = ""                # what was searched — always reported
    reason: str = ""               # why it could not be searched, if it could not
    checked: int = 0               # how many cases were examined

    @property
    def refuted(self) -> bool:
        return self.verdict == REFUTED


def _edges(graph, kind: str) -> list[tuple[str, str]]:
    return [(e.src, e.dst) for e in graph.edges if e.kind == kind]


def _check_converse(c: Conjecture, graph) -> Counterexample:
    """A converse says: the dependency runs both ways. Look for one that doesn't.

    The pattern proposed "B implies A" from an observed "A implies B". A
    counterexample is any *other* pair in the corpus where the forward edge exists
    and the reverse does not — that is direct evidence that this kind of edge is
    not symmetric here.
    """
    pairs = _edges(graph, "defined_by")
    if len(pairs) < 2:
        return Counterexample(
            c, CANNOT_SEARCH, checked=len(pairs),
            scope="defined_by edges in the corpus",
            reason=(f"only {len(pairs)} defined_by edge(s): with fewer than two "
                    f"there is nothing to generalise a symmetry from"))
    reverse = set(pairs)
    broken = [(a, b) for a, b in pairs if (b, a) not in reverse]
    if broken:
        a, b = broken[0]
        na, nb = graph.nodes.get(a), graph.nodes.get(b)
        return Counterexample(
            c, REFUTED, checked=len(pairs),
            scope=f"{len(pairs)} defined_by edge(s) in the corpus",
            witness=(f"{na.label if na else a} -> {nb.label if nb else b} exists, "
                     f"but the reverse does not; {len(broken)} of {len(pairs)} "
                     f"edges are one-directional"))
    return Counterexample(c, NO_COUNTEREXAMPLE, checked=len(pairs),
                          scope=f"{len(pairs)} defined_by edge(s) in the corpus")


def _check_transitivity(c: Conjecture, graph) -> Counterexample:
    """A transitivity conjecture says A depends on C. Look for A and C unrelated.

    The premise was "A refers to B and B refers to C". If A also cites C directly
    the conjecture is already true in the corpus; if A explicitly cites something
    *else* and never C, that is a counterexample.
    """
    refs: dict[str, set[str]] = {}
    for src, dst in _edges(graph, "refers_to"):
        refs.setdefault(src, set()).add(dst)
    if len(refs) < 2:
        return Counterexample(c, CANNOT_SEARCH, checked=len(refs),
                              scope="refers_to chains in the corpus",
                              reason="not enough reference chains to test")
    checked = 0
    for a, mids in refs.items():
        for b in mids:
            for cc in refs.get(b, ()):
                if cc == a:
                    continue
                checked += 1
                if cc not in refs.get(a, set()):
                    na = graph.nodes.get(a)
                    nc = graph.nodes.get(cc)
                    return Counterexample(
                        c, REFUTED, checked=checked,
                        scope=f"{checked} reference chain(s)",
                        witness=(f"{na.label if na else a} refers to "
                                 f"{graph.nodes[b].label if graph.nodes.get(b) else b} "
                                 f"which refers to {nc.label if nc else cc}, but "
                                 f"{na.label if na else a} never refers to "
                                 f"{nc.label if nc else cc}"))
    return Counterexample(c, NO_COUNTEREXAMPLE, checked=checked,
                          scope=f"{checked} reference chain(s)")


def _check_substitution(c: Conjecture, graph) -> Counterexample:
    """A substitution conjecture quantifies over a symbol. Look for a statement
    that uses the symbol only in a restricted way."""
    symbols = [p for p in c.premises if p.startswith("var:")]
    if not symbols:
        return Counterexample(c, CANNOT_SEARCH, checked=0,
                              scope="symbols in the corpus",
                              reason="the conjecture names no symbol to quantify over")
    checked = 0
    for node in graph.nodes.values():
        if node.kind not in ("theorem", "lemma", "proposition", "corollary"):
            continue
        if not any(s.split(":", 1)[1] in (node.raw or node.text) for s in symbols):
            continue
        checked += 1
        # a statement that mentions the symbol only inside a bound like s > 1 is
        # evidence the symbol is restricted, not universal
        body = (node.raw or node.text)
        if any(op in body for op in (">", "<", "\\le", "\\ge", "\\neq")):
            return Counterexample(
                c, REFUTED, checked=checked,
                scope=f"{checked} statement(s) mentioning the symbol",
                witness=(f"{node.label or node.id} constrains the symbol with a "
                         f"comparison, so the quantified form is stronger than "
                         f"what is stated"))
    return Counterexample(c, NO_COUNTEREXAMPLE, checked=checked,
                          scope=f"{checked} statement(s) mentioning the symbol")


def _check_generalisation(c: Conjecture, graph) -> Counterexample:
    """A generalisation says one statement implies two. Look for a case where the
    shared vocabulary is doing no work."""
    if len(c.premises) < 2:
        return Counterexample(c, CANNOT_SEARCH, checked=0,
                              scope="statement pairs",
                              reason="fewer than two premises")
    a = graph.nodes.get(c.premises[0])
    b = graph.nodes.get(c.premises[1])
    if not a or not b:
        return Counterexample(c, CANNOT_SEARCH, checked=0, scope="statement pairs",
                              reason="a premise is not in the graph")
    shared = normalise(a.text) & normalise(b.text)
    if not shared:
        return Counterexample(c, REFUTED, checked=1, scope="one statement pair",
                              witness="the two premises share no content words")
    return Counterexample(c, NO_COUNTEREXAMPLE, checked=1,
                          scope="one statement pair")


_CHECKERS = {
    "converse": _check_converse,
    "transitivity": _check_transitivity,
    "substitution": _check_substitution,
    "generalisation": _check_generalisation,
}


def search_counterexamples(conjectures, graph) -> list[Counterexample]:
    """Try to refute each conjecture. Reports CANNOT_SEARCH rather than guessing."""
    out: list[Counterexample] = []
    for c in conjectures:
        if c.note.startswith("PATTERN ERROR"):
            out.append(Counterexample(c, CANNOT_SEARCH, scope="",
                                      reason="the pattern itself failed"))
            continue
        checker = _CHECKERS.get(c.pattern)
        if checker is None:
            out.append(Counterexample(
                c, CANNOT_SEARCH, scope="",
                reason=f"no falsifier exists for pattern {c.pattern!r} — the "
                       f"conjecture is untested, not verified"))
            continue
        out.append(checker(c, graph))
    return out


def summarise(results: list[Counterexample]) -> dict:
    counts = {REFUTED: 0, NO_COUNTEREXAMPLE: 0, CANNOT_SEARCH: 0}
    for r in results:
        counts[r.verdict] = counts.get(r.verdict, 0) + 1
    return {"total": len(results), **counts,
            "checked": sum(r.checked for r in results)}
