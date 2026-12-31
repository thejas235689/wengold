"""Run from the repository root with python3 -m examples.verification_ml.replay."""
from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import tempfile

from wengold.learn import beal_agent, fermat_agent, poincare_agent
from wengold.learn.verification_ml import systemverilog

HERE = Path(__file__).resolve().parent
RTL = HERE.parent / "fifo_demo" / "rtl"


def generate(depth=4, width=8, seed=0):
    search = poincare_agent.run(depth, seed=seed)
    if not search["success"]:
        raise ValueError("learned trace missed the target, no replay generated")
    powers = beal_agent.run(width, seed)
    properties = []
    for name, (_, _, phrases, _) in fermat_agent.INTENTS.items():
        report = fermat_agent.run(phrases[0])
        if report["intent"] != name:
            raise ValueError(f"failed to retrieve the {name} template")
        properties.append(systemverilog(report))
    source = (HERE / "verification_ml.sv.in").read_text(encoding="utf-8")
    for marker, code in [("ASSERTIONS", "\n".join(properties)),
                         ("VECTORS", systemverilog(powers)),
                         ("TRACE", systemverilog(search))]:
        source = source.replace("// INSERT_" + marker, code)
    return source


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--depth", type=int, default=4, choices=poincare_agent.DEPTHS)
    p.add_argument("--width", type=int, default=8, choices=beal_agent.WIDTHS)
    p.add_argument("--seed", type=int, default=0)
    args = p.parse_args()
    with tempfile.TemporaryDirectory(prefix="wengold-ml-") as tmp:
        tb = Path(tmp) / "verification_ml.sv"
        tb.write_text(generate(args.depth, args.width, args.seed), encoding="utf-8")
        subprocess.run(["verilator", "--binary", "--timing", "--assert", "-j", "2",
                        "-CFLAGS", "-std=c++20", "--top-module", "verification_ml",
                        f"-GADDR_W={args.depth.bit_length() - 1}", f"-GWIDTH={args.width}",
                        RTL / "fifo_mem.sv", RTL / "sync_fifo.sv", tb], cwd=tmp, check=True)
        subprocess.run([Path(tmp) / "obj_dir" / "Vverification_ml"], cwd=tmp, check=True)


if __name__ == "__main__":
    main()
