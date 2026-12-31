"""Bounded dependency-aware parallel execution for WENGOLD agents."""
from __future__ import annotations

from collections import deque
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass
from time import monotonic
from types import MappingProxyType
from typing import Any, Callable, Mapping

__all__ = ["AgentTask", "AgentResult", "ParallelAgentRunner"]


@dataclass(frozen=True)
class AgentTask:
    task_id: str
    role: str
    prompt: str
    depends_on: tuple[str, ...] = ()
    priority: int = 0

    def __post_init__(self) -> None:
        if (not isinstance(self.depends_on, (tuple, list)) or
                not all(isinstance(dep, str) and dep for dep in self.depends_on)):
            raise ValueError("depends_on must contain non-empty task IDs")
        # The preflight and worker dispatch must see the same dependency graph.
        object.__setattr__(self, "depends_on", tuple(self.depends_on))


@dataclass(frozen=True)
class AgentResult:
    task_id: str
    role: str
    status: str
    output: Any = None
    error: str = ""
    started_at: float = 0.0
    finished_at: float = 0.0

    @property
    def duration(self) -> float:
        return max(0.0, self.finished_at - self.started_at)


AgentCallable = Callable[[AgentTask, Mapping[str, AgentResult], Any], Any]


@dataclass
class ParallelAgentRunner:
    """Run independent agents concurrently, respecting explicit dependencies.

    The injected backend decides whether inference is concurrent, batched or
    serialized. This scheduler does not claim that model weights are shared.
    """

    run_agent: AgentCallable
    max_workers: int = 8

    def __post_init__(self) -> None:
        if type(self.max_workers) is not int or self.max_workers < 1:
            raise ValueError("max_workers must be a positive integer")

    def run(self, tasks: list[AgentTask], context: Any = None) -> list[AgentResult]:
        # Validate the complete plan before starting any worker, even an
        # independent task in a graph with a disconnected dependency cycle.
        tasks = tuple(tasks)
        by_id: dict[str, AgentTask] = {}
        for task in tasks:
            if not isinstance(task.task_id, str) or not task.task_id or task.task_id in by_id:
                raise ValueError(f"empty or duplicate task_id: {task.task_id!r}")
            by_id[task.task_id] = task
        for task in tasks:
            unknown = set(task.depends_on) - by_id.keys()
            if unknown:
                raise ValueError(f"{task.task_id} has unknown dependencies: {sorted(unknown)}")
            if task.task_id in task.depends_on:
                raise ValueError(f"{task.task_id} cannot depend on itself")
            if len(set(task.depends_on)) != len(task.depends_on):
                raise ValueError(f"{task.task_id} has duplicate dependencies")

        # Kahn's algorithm: a successful preflight removes every vertex.
        # No callable is invoked until this validation has finished.
        degree = {task.task_id: len(task.depends_on) for task in tasks}
        dependants: dict[str, list[str]] = {task_id: [] for task_id in by_id}
        for task in tasks:
            for dep in task.depends_on:
                dependants[dep].append(task.task_id)
        ready = deque(task_id for task_id in by_id if degree[task_id] == 0)
        visited = 0
        while ready:
            task_id = ready.popleft()
            visited += 1
            for dependant in dependants[task_id]:
                degree[dependant] -= 1
                if degree[dependant] == 0:
                    ready.append(dependant)
        if visited != len(by_id):
            blocked = [task_id for task_id in by_id if degree[task_id] > 0]
            raise ValueError(f"dependency cycle among tasks: {blocked}")

        order = {task.task_id: i for i, task in enumerate(tasks)}
        results: dict[str, AgentResult] = {}
        pending = set(by_id)
        running: dict[Future, AgentTask] = {}

        def invoke(task: AgentTask, dependencies: dict[str, AgentResult]) -> AgentResult:
            started = monotonic()
            try:
                output = self.run_agent(task, MappingProxyType(dependencies), context)
                return AgentResult(task.task_id, task.role, "completed",
                                   output=output, started_at=started,
                                   finished_at=monotonic())
            except Exception as exc:
                return AgentResult(task.task_id, task.role, "failed",
                                   error=f"{type(exc).__name__}: {exc}",
                                   started_at=started, finished_at=monotonic())

        with ThreadPoolExecutor(max_workers=self.max_workers,
                                thread_name_prefix="wengold-agent") as pool:
            while pending or running:
                progressed = False
                for task_id in sorted(tuple(pending),
                                      key=lambda key: (-by_id[key].priority, order[key])):
                    task = by_id[task_id]
                    states = [results[d].status for d in task.depends_on if d in results]
                    if any(state in {"failed", "blocked"} for state in states):
                        results[task_id] = AgentResult(
                            task_id, task.role, "blocked",
                            error="one or more dependencies did not complete")
                        pending.remove(task_id)
                        progressed = True
                    elif len(states) == len(task.depends_on) and len(running) < self.max_workers:
                        deps = {d: results[d] for d in task.depends_on}
                        future = pool.submit(invoke, task, deps)
                        running[future] = task
                        pending.remove(task_id)
                        progressed = True

                if running:
                    done, _ = wait(tuple(running), return_when=FIRST_COMPLETED)
                    for future in done:
                        task = running.pop(future)
                        results[task.task_id] = future.result()
                        progressed = True
                elif pending and not progressed:
                    cycle = sorted(pending, key=lambda key: order[key])
                    raise ValueError(f"dependency cycle among tasks: {cycle}")

        return [results[task.task_id] for task in tasks]
