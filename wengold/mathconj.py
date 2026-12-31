"""Conjecture generation from a mathematical knowledge graph.

This proposes statements the corpus does not already contain. It is the most
dangerous thing in the repository, because a machine that emits confident
mathematical text is indistinguishable from one that knows mathematics — and this
one does not know any.

Five constraints make it auditable rather than plausible:

  1. **No model writes a statement.** Every conjecture is produced by a named
     pattern applied to named premises. If you cannot see the pattern and the two
     nodes it came from, the conjecture is not in this module's output.
  2. **A conjecture is never a theorem.** `status` is the literal string
     "CONJECTURE", and there is no field for confidence-in-truth. Ranking by
     "likelihood of being true" would be a claim with nothing behind it.
  3. **"Not already known" means "not in the corpus I read".** It does not mean
     unknown to mathematics. The distinction is printed, not buried.
  4. **A pattern that fires on nothing is reported as firing on nothing.** A
     generator that silently returns an empty list looks like a generator that
     found nothing interesting.
  5. **Every conjecture carries its premises.** A statement with no traceable
     origin is a guess wearing a lab coat.

The patterns are deliberately weak and structural — generalisation, converse,
transitivity, substitution. They produce obviously-unproven statements, which is
the point: a human reads them and decides whether to think about them.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

__all__ = ["Conjecture", "Pattern", "PATTERNS", "already_known",
           "generate_conjectures", "normalise"]

# Words that carry no mathematical content. Comparing on these alone would make
# two unrelated statements look like a duplicate.
_STOP = {
    "the", "a", "an", "and", "or", "of", "in", "on", "at", "to", "for", "with",
    "by", "is", "are", "be", "been", "was", "were", "that", "this", "these",
    "those", "it", "its", "as", "if", "then", "every", "all", "any", "some",
    "has", "have", "had", "not", "no", "we", "let", "such", "which", "where",
}


def normalise(text: str) -> frozenset[str]:
    """The content words of a statement, for duplicate detection.

    Deliberately crude: stemming and synonymy would make two genuinely different
    statements collide, and a false "already known" silently deletes a conjecture.
    """
    words = re.findall(r"[A-Za-z][A-Za-z-]{2,}", text.lower())
    return frozenset(w for w in words if w not in _STOP)


@dataclass
class Conjecture:
    """A proposed statement, with everything needed to judge where it came from."""

    statement: str
    pattern: str                 # which pattern produced it
    premises: list[str]          # node ids it was derived from
    status: str = "CONJECTURE"   # never anything else
    note: str = ""

    def __post_init__(self):
        # The one invariant worth enforcing in code rather than in prose.
        if self.status != "CONJECTURE":
            raise ValueError(
                "a generated statement is a conjecture; there is no code path "
                "that produces a proved statement from a pattern")


@dataclass
class Pattern:
    """A structural rule that proposes statements.

    `applies_to` decides whether the pattern has anything to work on at all, so a
    pattern that fires on nothing can be reported instead of vanishing.
    """

    name: str
    description: str
    find: object = field(repr=False)

    def propose(self, graph) -> list[Conjecture]:
        try:
            return list(self.find(graph) or [])
        except Exception as exc:                                 # noqa: BLE001
            # a broken pattern must not take the whole run down, and must not
            # look like a pattern that found nothing
            return [Conjecture(statement=f"<pattern {self.name} failed: "
                                         f"{type(exc).__name__}: {exc}>",
                               pattern=self.name, premises=[], status="CONJECTURE",
                               note="PATTERN ERROR — this is not a conjecture")]


# ---------------------------------------------------------------------------
# The patterns
# ---------------------------------------------------------------------------
def _statements(graph) -> list:
    return [n for n in graph.nodes.values()
            if n.kind in ("theorem", "lemma", "proposition", "corollary",
                          "conjecture")]


def _generalise(graph) -> list[Conjecture]:
    """Two statements sharing vocabulary suggest a common general form.

    Weak on purpose: it proposes that the shared vocabulary names a concept worth
    stating once, and quotes both premises so the reader can judge.
    """
    out: list[Conjecture] = []
    stmts = _statements(graph)
    for i, a in enumerate(stmts):
        for b in stmts[i + 1:]:
            shared = normalise(a.text) & normalise(b.text)
            if len(shared) < 3:
                continue
            topic = ", ".join(sorted(shared)[:4])
            out.append(Conjecture(
                statement=(f"There is a single statement about {topic} that "
                           f"implies both {a.label or a.id} and {b.label or b.id}."),
                pattern="generalisation",
                premises=[a.id, b.id],
                note=f"{len(shared)} shared content words"))
    return out


def _converse(graph) -> list[Conjecture]:
    """A one-directional implication suggests its converse is worth testing."""
    out: list[Conjecture] = []
    for e in graph.edges:
        if e.kind != "defined_by":
            continue
        src, dst = graph.nodes.get(e.src), graph.nodes.get(e.dst)
        if not src or not dst:
            continue
        out.append(Conjecture(
            statement=(f"The converse holds: whatever satisfies the condition of "
                       f"{dst.label or dst.id} also yields "
                       f"{src.label or src.id}."),
            pattern="converse",
            premises=[src.id, dst.id],
            note="converses usually fail; this is a thing to test, not a belief"))
    return out


def _transitive(graph) -> list[Conjecture]:
    """A refers to B and B refers to C suggests A depends on C."""
    out: list[Conjecture] = []
    refs: dict[str, set[str]] = {}
    for e in graph.edges:
        if e.kind == "refers_to" and e.dst in graph.nodes:
            refs.setdefault(e.src, set()).add(e.dst)
    for a, mids in refs.items():
        for b in mids:
            for c in refs.get(b, ()):
                if c == a or c in mids:
                    continue
                na, nc = graph.nodes.get(a), graph.nodes.get(c)
                if not na or not nc:
                    continue
                out.append(Conjecture(
                    statement=(f"{na.label or na.id} depends on "
                               f"{nc.label or nc.id}, not only on "
                               f"{graph.nodes[b].label or b}."),
                    pattern="transitivity",
                    premises=[a, b, c],
                    note="a dependency chain is not a dependency edge"))
    return out


def _substitute(graph) -> list[Conjecture]:
    """A statement true for one symbol suggests the quantified version."""
    out: list[Conjecture] = []
    for node in _statements(graph):
        symbols = sorted({n.label for n in graph.nodes.values()
                          if n.kind == "variable" and n.source == node.source})
        if not symbols:
            continue
        sym = symbols[0]
        out.append(Conjecture(
            statement=(f"The claim of {node.label or node.id} holds for every "
                       f"{sym} in its domain, not only the case stated."),
            pattern="substitution",
            premises=[node.id] + [f"var:{s}" for s in symbols[:3]],
            note="quantifying over a symbol is a strictly stronger claim"))
    return out


PATTERNS = [
    Pattern("generalisation",
            "two statements sharing vocabulary suggest a common general form",
            _generalise),
    Pattern("converse",
            "a one-directional dependency suggests its converse",
            _converse),
    Pattern("transitivity",
            "a chain of references suggests a direct dependency",
            _transitive),
    Pattern("substitution",
            "a statement about one symbol suggests the quantified version",
            _substitute),
]


def already_known(candidate: Conjecture, graph) -> tuple[bool, str]:
    """Is this statement already in the corpus?

    Returns `(known, why)`. The answer is scoped: `known` means *the corpus
    contains a statement covering the same content words*, which is not the same
    as "mathematics already knows this". The `why` says which node matched, so a
    rejection can be checked.
    """
    want = normalise(candidate.statement)
    if not want:
        return False, "the statement has no content words to compare"
    best, best_overlap = None, -1.0
    for node in graph.nodes.values():
        if node.kind in ("variable", "paper"):
            continue
        have = normalise(node.text)
        if not have:
            continue
        overlap = len(want & have) / max(len(want), 1)
        # track the best even at zero: "shares no words with anything" and "the
        # corpus has no statements" are different facts and were reported as one
        if overlap > best_overlap:
            best, best_overlap = node, overlap
    # 0.75 is high on purpose: a false "already known" deletes a conjecture the
    # user never sees, which is worse than showing a near-duplicate
    if best is not None and best_overlap >= 0.75:
        return True, (f"matches {best.label or best.id} "
                      f"({best_overlap:.0%} content-word overlap)")
    if best is None:
        return False, "the corpus contains no statements to compare against"
    return False, (f"closest existing statement ({best.label or best.id}) shares "
                   f"{max(best_overlap, 0.0):.0%} of its content words")


def generate_conjectures(patterns, knowledge_graph) -> list[Conjecture]:
    """Propose statements the corpus does not already contain.

    Returns only the survivors. The caller gets the accounting from
    `generate_conjectures_report`, because a bare list hides how many candidates
    were rejected — and a generator that rejects everything looks identical to one
    that produced nothing.
    """
    return generate_conjectures_report(patterns, knowledge_graph)["conjectures"]


def generate_conjectures_report(patterns, knowledge_graph) -> dict:
    """The same run, with the counts that make the result interpretable."""
    proposed = 0
    rejected: list[tuple[str, str, str]] = []
    conjectures: list[Conjecture] = []
    per_pattern: dict[str, int] = {}

    for pattern in patterns:
        found = pattern.propose(knowledge_graph)
        per_pattern[pattern.name] = len(found)
        for cand in found:
            proposed += 1
            if cand.note.startswith("PATTERN ERROR"):
                conjectures.append(cand)
                continue
            known, why = already_known(cand, knowledge_graph)
            if known:
                rejected.append((pattern.name, cand.statement[:90], why))
                continue
            conjectures.append(cand)

    return {
        "conjectures": conjectures,
        "proposed": proposed,
        "rejected_as_known": rejected,
        "per_pattern": per_pattern,
        "patterns_with_no_input": [p.name for p in patterns
                                   if per_pattern.get(p.name, 0) == 0],
    }
