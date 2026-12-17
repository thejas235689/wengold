"""Assumptions a result rests on, and what happens when one is refuted.

A learned result is only as good as its premises. Some premises are proved; some
are conjectures that nobody has settled. The Generalized Riemann Hypothesis is the
second kind: it is **unproven**, and every algorithmic result that says "assuming
GRH" is conditional on it.

This module makes that conditionality explicit and mechanical, in the same way the
RTL kernel makes evidence invalidation mechanical:

  * an assumption has a status, and the only statuses are `UNPROVEN` and
    `REFUTED`. There is no `PROVED` for an assumption, because an assumption is by
    definition the thing you did not prove.
  * a result that rests on an assumption is `CONDITIONAL`, never `VALID`. The two
    are different answers and collapsing them is how a conditional theorem gets
    quoted as an unconditional one.
  * **refuting an assumption invalidates everything downstream.** This is the
    point: when a premise falls, the results resting on it do not become "probably
    still fine" — they become unsupported, immediately, with the chain reported.

Why this lives in the ML module: a learner's output is a number, and a number with
no stated premises is the most quotable and least checkable thing a tool can emit.
Attaching assumptions to results makes them as conditional as they actually are.
"""
from __future__ import annotations

from dataclasses import dataclass, field

__all__ = ["Assumption", "AssumptionSet", "ResultStatus", "KNOWN_ASSUMPTIONS",
           "assumption", "conditional_result"]

UNPROVEN = "UNPROVEN"
REFUTED = "REFUTED"


@dataclass(frozen=True)
class Assumption:
    """A premise that has not been established.

    `status` is constrained to two values on purpose. An assumption that could be
    marked PROVED would stop being an assumption, and the code that depends on it
    would silently upgrade from conditional to unconditional.
    """

    id: str
    statement: str
    status: str = UNPROVEN
    note: str = ""
    source: str = ""

    def __post_init__(self):
        if self.status not in (UNPROVEN, REFUTED):
            raise ValueError(
                f"an assumption is UNPROVEN or REFUTED, never {self.status!r}. "
                f"If it were proved it would be a theorem, and nothing resting "
                f"on it would be conditional.")


class ResultStatus:
    """The status of a result, given what it rests on."""

    VALID = "VALID"                 # rests on nothing unproven
    CONDITIONAL = "CONDITIONAL"     # rests on at least one unproven assumption
    INVALIDATED = "INVALIDATED"     # rests on a refuted assumption


# The assumptions this repository knows by name. Only ones a result could
# legitimately cite; adding an entry here does not make it true, it makes it
# citable and therefore checkable.
KNOWN_ASSUMPTIONS: dict[str, Assumption] = {
    "GRH": Assumption(
        id="GRH",
        statement=("The Generalized Riemann Hypothesis: every non-trivial zero "
                   "of every Dirichlet L-function has real part 1/2."),
        status=UNPROVEN,
        note=("Unproven. Used in algorithmic number theory to make runtime bounds "
              "provable; a result citing it is conditional on an open problem."),
        source="Dirichlet / Riemann, 1859; generalised 1884"),
    "RH": Assumption(
        id="RH",
        statement=("The Riemann Hypothesis: every non-trivial zero of the Riemann "
                   "zeta function has real part 1/2."),
        status=UNPROVEN,
        note="Unproven since 1859; a Clay Millennium Prize problem.",
        source="Riemann, 1859"),
    "P_NE_NP": Assumption(
        id="P_NE_NP",
        statement="P is not equal to NP.",
        status=UNPROVEN,
        note="Unproven; a Clay Millennium Prize problem.",
        source="Cook, 1971"),
}


def assumption(name: str) -> Assumption:
    """Look one up by name. An unknown name is refused, not invented."""
    key = name.strip().upper()
    if key not in KNOWN_ASSUMPTIONS:
        raise KeyError(
            f"{name!r} is not a known assumption. Known: "
            f"{', '.join(sorted(KNOWN_ASSUMPTIONS))}. An assumption that is not "
            f"in this table cannot be cited, because nothing would check it.")
    return KNOWN_ASSUMPTIONS[key]


@dataclass
class AssumptionSet:
    """The premises one result rests on, and whether it can be trusted."""

    assumptions: list[Assumption] = field(default_factory=list)
    result_id: str = ""

    def add(self, name: str | Assumption) -> "AssumptionSet":
        a = name if isinstance(name, Assumption) else assumption(name)
        if all(x.id != a.id for x in self.assumptions):
            self.assumptions.append(a)
        return self

    @property
    def status(self) -> str:
        """VALID only when nothing unproven is being relied on."""
        if any(a.status == REFUTED for a in self.assumptions):
            return ResultStatus.INVALIDATED
        if self.assumptions:
            return ResultStatus.CONDITIONAL
        return ResultStatus.VALID

    def describe(self) -> str:
        if not self.assumptions:
            return f"{self.result_id or 'result'}: VALID (rests on no assumption)"
        parts = []
        for a in self.assumptions:
            parts.append(f"{a.id} [{a.status}]")
        return (f"{self.result_id or 'result'}: {self.status} "
                f"(rests on {', '.join(parts)})")

    def refute(self, name: str) -> list[str]:
        """Refute an assumption and report what stops being supported.

        Returns the ids of assumptions that are now refuted. The caller's result
        becomes INVALIDATED automatically — the status is derived, never stored,
        so it cannot go stale.
        """
        a = assumption(name)
        hit = [x for x in self.assumptions if x.id == a.id]
        if not hit:
            return []
        # frozen dataclass: replace rather than mutate
        self.assumptions = [
            Assumption(x.id, x.statement, REFUTED, x.note, x.source)
            if x.id == a.id else x for x in self.assumptions]
        return [a.id]

    def to_json(self) -> dict:
        return {
            "result": self.result_id,
            "status": self.status,
            "assumptions": [
                {"id": a.id, "statement": a.statement, "status": a.status,
                 "note": a.note, "source": a.source}
                for a in self.assumptions],
        }


def conditional_result(result_id: str, *names: str) -> AssumptionSet:
    """Attach assumptions to a result, e.g. `conditional_result("rl", "GRH")`."""
    s = AssumptionSet(result_id=result_id)
    for n in names:
        s.add(n)
    return s
