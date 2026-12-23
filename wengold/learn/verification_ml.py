"""Shared CLI, desktop and simulation views of the local DV experiments."""
from __future__ import annotations

from . import beal_agent, fermat_agent, poincare_agent


def run(task, *, seed=0, depth=None, episodes=2000, width=None, requirement=None):
    for flag, value, expected in (("width", width, "beal"), ("depth", depth, "poincare"),
                                  ("requirement", requirement, "fermat")):
        if value is not None and task != expected:
            raise ValueError(f"--{flag} belongs to learn {expected}")
    if task == "beal":
        return beal_agent.run(8 if width is None else width, seed)
    if task == "poincare":
        return poincare_agent.run(4 if depth is None else depth, episodes, seed)
    if task == "fermat":
        return fermat_agent.run(fermat_agent.DEFAULT if requirement is None else requirement)
    raise ValueError("unknown verification experiment")


def table(report):
    """Display model output alongside exact reference values."""
    if "vectors" in report:
        rows = []
        for v in report["vectors"]:
            a, x, b, y, c, z = v["terms"]
            score = "Control" if v["score"] is None else f"{v['score']:.1%}"
            label = "False equality" if v["alias"] else "Overflow" if v["overflow"] else "Fits"
            rows.append((f"{a}^{x} + {b}^{y} vs {c}^{z}", score,
                         str(v["lhs_word"]), str(v["rhs_word"]), label))
        return ("Expression", "Tree score", "LHS word", "RHS word", "Exact check"), rows
    if "trace" in report:
        return ("Cycle", "Write", "Read", "Data (hex)", "Before", "After", "Target"), [
            (str(r["cycle"]), str(r["wr_en"]), str(r["rd_en"]), f"{r['wr_data']:02X}",
             str(r["before"]), str(r["after"]), r["hit"] or "") for r in report["trace"]]
    return (), []


def systemverilog(report):
    """Fragments for the tasks in examples/verification_ml/verification_ml.sv.in."""
    if "sva" in report:
        return report["sva"] or ""
    if "vectors" in report:
        w = report["width"]
        return "\n".join(
            "check_power(" + ", ".join(map(str, v["terms"])) +
            f", {w}'d{v['lhs_word']}, {w}'d{v['rhs_word']});" for v in report["vectors"])
    return "\n".join(f"step({r['wr_en']}, {r['rd_en']}, 8'h{r['wr_data']:02X});"
                     for r in report["trace"])


def describe(report):
    lines = [report["agent"], report["summary"]]
    headers, rows = table(report)
    if headers:
        widths = [max(map(len, col)) for col in zip(headers, *rows)]
        lines.extend("  ".join(s.ljust(n) for s, n in zip(row, widths)).rstrip()
                     for row in [headers, *rows])
    else:
        lines.append(report["sva"] or "No SVA emitted. Try one supported FIFO flag requirement.")
    return "\n".join([*lines, report["scope"]])
