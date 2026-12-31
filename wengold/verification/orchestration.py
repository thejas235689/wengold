"""Bounded multi-agent Loop & Stitch orchestration.

Agents propose work and return structured results. Only real tool adapters
produce verification verdicts; this layer coordinates them and records events.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Protocol

from ..ledger.store import Ledger


class AgentStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    ERROR = "error"
    INCONCLUSIVE = "inconclusive"
    BLOCKED = "blocked"


class RunStatus(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    BLOCKED = "blocked"
    INCOMPLETE = "incomplete"


@dataclass(frozen=True)
class AgentTask:
    agent_id: str
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentReport:
    agent_id: str
    status: AgentStatus
    outputs: Mapping[str, Any] = field(default_factory=dict)
    findings: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    retryable: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "status": self.status.value,
            "outputs": dict(self.outputs),
            "findings": list(self.findings),
            "evidence_refs": list(self.evidence_refs),
            "retryable": self.retryable,
        }


class VerificationAgent(Protocol):
    """An agent adapter. It must return a structured report, not prose-only."""

    task: AgentTask

    def execute(self, context: Mapping[str, Any]) -> AgentReport: ...


@dataclass(frozen=True)
class LoopPolicy:
    max_iterations: int = 3
    stop_on_non_retryable_failure: bool = True

    def __post_init__(self) -> None:
        if type(self.max_iterations) is not int or not 1 <= self.max_iterations <= 20:
            raise ValueError("max_iterations must be an integer in 1..20")


@dataclass(frozen=True)
class StitchResult:
    outputs: Mapping[str, Any]
    conflicts: Mapping[str, tuple[tuple[str, Any], ...]]
    missing_required: tuple[str, ...]

    @property
    def consistent(self) -> bool:
        return not self.conflicts and not self.missing_required

    def as_dict(self) -> dict[str, Any]:
        return {
            "outputs": dict(self.outputs),
            "conflicts": {
                key: [{"agent_id": agent, "value": value} for agent, value in values]
                for key, values in self.conflicts.items()
            },
            "missing_required": list(self.missing_required),
            "consistent": self.consistent,
        }


class Stitcher:
    """Merge independent agent outputs without silently choosing a winner."""

    def stitch(
        self,
        reports: list[AgentReport],
        *,
        required_keys: tuple[str, ...] = (),
        resolutions: Mapping[str, str] | None = None,
    ) -> StitchResult:
        resolutions = resolutions or {}
        candidates: dict[str, list[tuple[str, Any]]] = {}
        for report in sorted(reports, key=lambda item: item.agent_id):
            if report.status is not AgentStatus.PASS:
                continue
            for key, value in report.outputs.items():
                candidates.setdefault(key, []).append((report.agent_id, value))

        merged: dict[str, Any] = {}
        conflicts: dict[str, tuple[tuple[str, Any], ...]] = {}
        for key, values in sorted(candidates.items()):
            distinct = []
            for item in values:
                if not any(item[1] == prior[1] for prior in distinct):
                    distinct.append(item)
            if len(distinct) == 1:
                merged[key] = distinct[0][1]
                continue
            chosen_agent = resolutions.get(key)
            chosen = [value for agent, value in values if agent == chosen_agent]
            if chosen_agent is not None and chosen:
                merged[key] = chosen[0]
            else:
                conflicts[key] = tuple(values)

        missing = tuple(sorted(key for key in required_keys if key not in merged))
        return StitchResult(merged, conflicts, missing)


@dataclass
class LoopStitchResult:
    status: RunStatus
    iterations: int
    reports: list[AgentReport]
    stitch: StitchResult
    history: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "iterations": self.iterations,
            "reports": [report.as_dict() for report in self.reports],
            "stitch": self.stitch.as_dict(),
            "history": self.history,
            "claim": "orchestration_result_not_automatic_signoff",
        }


class LoopStitchCoordinator:
    """Run dependency-ordered agents in bounded feedback loops, then stitch."""

    def __init__(self, stitcher: Stitcher | None = None) -> None:
        self.stitcher = stitcher or Stitcher()

    def run(
        self,
        agents: list[VerificationAgent],
        *,
        context: Mapping[str, Any] | None = None,
        policy: LoopPolicy | None = None,
        required_outputs: tuple[str, ...] = (),
        resolutions: Mapping[str, str] | None = None,
        ledger: Ledger | None = None,
    ) -> LoopStitchResult:
        policy = policy or LoopPolicy()
        if not agents:
            raise ValueError("at least one verification agent is required")
        ordered = self._order_agents(agents)
        if ledger is not None and not ledger.audit().ok:
            raise RuntimeError("existing Loop & Stitch ledger failed hash-chain audit")
        base_context = dict(context or {})
        history: list[dict[str, Any]] = []
        final_reports: list[AgentReport] = []
        final_stitch = StitchResult({}, {}, tuple(sorted(required_outputs)))
        status = RunStatus.INCOMPLETE

        for iteration in range(1, policy.max_iterations + 1):
            reports: list[AgentReport] = []
            by_report: dict[str, AgentReport] = {}
            for agent in ordered:
                task = agent.task
                dependencies = [by_report[dep] for dep in task.depends_on]
                failed_deps = [dep for dep in dependencies if dep.status is not AgentStatus.PASS]
                if failed_deps:
                    report = AgentReport(
                        task.agent_id, AgentStatus.BLOCKED,
                        findings=("blocked by dependencies: " + ", ".join(dep.agent_id for dep in failed_deps),),
                        retryable=all(dep.retryable for dep in failed_deps),
                    )
                else:
                    # Only explicitly declared, successful dependency outputs
                    # enter this callback. Resolve conflicts before execution,
                    # not after an agent has acted on silently overwritten data.
                    dependency_stitch = self.stitcher.stitch(dependencies, resolutions=resolutions)
                    overlap = [key for key, value in dependency_stitch.outputs.items()
                               if key in base_context and base_context[key] != value]
                    if dependency_stitch.conflicts or overlap:
                        report = AgentReport(
                            task.agent_id, AgentStatus.BLOCKED,
                            findings=("conflicting dependency/context outputs; review before execution",),
                        )
                        reports.append(report)
                        by_report[task.agent_id] = report
                        continue
                    try:
                        report = agent.execute({**base_context, **dependency_stitch.outputs})
                        if report.agent_id != task.agent_id:
                            raise ValueError(
                                f"agent {task.agent_id!r} returned report for {report.agent_id!r}"
                            )
                    except Exception as exc:
                        report = AgentReport(
                            task.agent_id, AgentStatus.ERROR,
                            findings=(f"agent execution raised {type(exc).__name__}: {exc}",),
                            retryable=False,
                        )
                reports.append(report)
                by_report[task.agent_id] = report

            stitch = self.stitcher.stitch(
                reports, required_keys=required_outputs, resolutions=resolutions
            )
            all_passed = all(r.status is AgentStatus.PASS for r in reports)
            if all_passed and stitch.consistent:
                status = RunStatus.PASS
            elif any(r.status is AgentStatus.FAIL and not r.retryable for r in reports):
                status = RunStatus.FAIL
            elif any(r.status in (AgentStatus.ERROR, AgentStatus.BLOCKED)
                     and not r.retryable for r in reports):
                status = RunStatus.BLOCKED
            elif any(r.status in (AgentStatus.FAIL, AgentStatus.INCONCLUSIVE, AgentStatus.BLOCKED)
                     for r in reports):
                status = RunStatus.INCOMPLETE
            elif not stitch.consistent:
                status = RunStatus.BLOCKED
            else:
                status = RunStatus.INCOMPLETE

            entry = {
                "iteration": iteration,
                "reports": [r.as_dict() for r in reports],
                "stitch": stitch.as_dict(),
                "status": status.value,
            }
            history.append(entry)
            if ledger is not None:
                ledger.append("loop_stitch_iteration", entry)

            final_reports, final_stitch = reports, stitch
            if status is RunStatus.PASS:
                break
            if status in (RunStatus.FAIL, RunStatus.BLOCKED):
                break
            if policy.stop_on_non_retryable_failure and any(
                r.status is not AgentStatus.PASS and not r.retryable
                for r in reports
            ):
                # INCONCLUSIVE evidence is not a materialized tool failure.
                # Stop without relabelling the outcome as FAIL or PASS.
                break

        result = LoopStitchResult(status, len(history), final_reports, final_stitch, history)
        if ledger is not None:
            ledger.append("loop_stitch_result", result.as_dict())
        return result

    @staticmethod
    def _order_agents(agents: list[VerificationAgent]) -> list[VerificationAgent]:
        by_id = {agent.task.agent_id: agent for agent in agents}
        if any(not isinstance(key, str) or not key for key in by_id):
            raise ValueError("agent IDs must be nonempty strings")
        if len(by_id) != len(agents):
            raise ValueError("agent IDs must be unique")
        for agent in agents:
            unknown = set(agent.task.depends_on) - set(by_id)
            if unknown:
                raise ValueError(
                    f"agent {agent.task.agent_id!r} has unknown dependencies: {sorted(unknown)}"
                )

        ordered: list[VerificationAgent] = []
        remaining = dict(by_id)
        while remaining:
            ready = sorted(
                agent_id for agent_id, agent in remaining.items()
                if set(agent.task.depends_on).issubset(
                    {item.task.agent_id for item in ordered}
                )
            )
            if not ready:
                raise ValueError("agent dependency graph contains a cycle")
            for agent_id in ready:
                ordered.append(remaining.pop(agent_id))
        return ordered
