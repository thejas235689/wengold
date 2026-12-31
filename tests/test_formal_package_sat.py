"""Real native Yosys/slang formal package checks and independent controls."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
from itertools import product

import pytest

from wengold.formal.package_sat import prove_package, _yosys_command
from wengold.formal.rtl_model import UnsupportedConstruct


@pytest.fixture
def package_design(tmp_path):
    package = tmp_path / "alu package.sv"
    package.write_text("""package alu_pkg;
      typedef logic [3:0] word_t;
      localparam word_t MASK = 4'h5;
      localparam word_t LIMIT = 4'h3;
      localparam word_t INITIAL_VALUE = 4'h0;
    endpackage
    """)
    design = tmp_path / "alu design.sv"
    design.write_text("""module alu(input logic [3:0] a, output logic [3:0] q);
      import alu_pkg::*;
      word_t intermediate;
      assign intermediate = a ^ MASK;
      assign q = intermediate;
      // endmodule in a comment must not be selected.
    endmodule
    """)
    return design, package


@pytest.fixture
def real_slang_yosys():
    try:
        return _yosys_command()
    except UnsupportedConstruct as exc:
        if os.environ.get("WENGOLD_REQUIRE_YOSYS_SLANG") == "1":
            pytest.fail(f"required native Yosys/slang backend is unavailable: {exc}")
        pytest.skip(str(exc))


def _cli(design, *args):
    return subprocess.run([sys.executable, "-m", "wengold.cli", "formal", str(design), *args],
                          text=True, capture_output=True, timeout=120)


def test_actual_package_proof_and_negative_mutation(package_design, real_slang_yosys):
    design, package = package_design
    args = ["--source", str(package), "--engine", "yosys-slang", "--property", "q == (a ^ 4'h5)"]
    result = _cli(design, *args)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert "proof" in result.stdout and "exhaustive combinational SAT" in result.stdout
    # Mutate actual package, not expected property: real counterexample required.
    package.write_text(package.read_text().replace("4'h5", "4'h6"))
    result = _cli(design, *args)
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "counterexample" in result.stdout and "model found: FAIL!" in result.stdout


def test_actual_fail_closed_cases(package_design, real_slang_yosys):
    design, package = package_design
    for sources, prop in [([], "1'b1"), ([str(package)], "missing_signal"),
                          ([str(package)], "q == 4'hx")]:
        result = _cli(design, "--engine", "yosys-slang",
                      *(["--source", sources[0]] if sources else []), "--property", prop)
        assert result.returncode == 2, (result.stdout, result.stderr)
        assert "proof  p" not in result.stdout


def test_actual_qualifications_wrapped_assert_and_bit_truth(package_design, real_slang_yosys):
    design, package = package_design
    results = prove_package(str(design), [str(package)],
                            ["assert property (1'b1);", "4'b0010", "q == (a ^ alu_pkg::MASK)"])
    assert [result.status for result in results] == ["proof"] * 3


def test_refuses_unsafe_or_misleading_inputs(package_design, monkeypatch):
    design, package = package_design
    for prop in ["q); assign q = 0; (q", "q |-> a", "$finish", "q /* comment */", "__wengold_package_sat_property"]:
        with pytest.raises(UnsupportedConstruct):
            prove_package(str(design), [str(package)], [prop])
    result = _cli(design, "--engine", "yosys-slang", "--clock", "clk", "--property", "1'b1")
    assert result.returncode == 2 and "combinational only" in result.stdout
    result = _cli(design, "--source", str(package), "--property", "1'b1")
    assert result.returncode == 2 and "require an explicit external" in result.stdout
    monkeypatch.setattr(shutil, "which", lambda _: None)
    with pytest.raises(UnsupportedConstruct, match="Yosys with slang support"):
        prove_package(str(design), [str(package)], ["1'b1"])


def test_actual_sequential_and_undriven_refused_in_combinational_mode(package_design, real_slang_yosys):
    design, package = package_design
    design.write_text("""module alu(input logic clk, input logic a, output logic q);
      import alu_pkg::*;
      always_ff @(posedge clk) q <= a;
    endmodule
    """)
    args = ["--engine", "yosys-slang", "--source", str(package), "--property", "q == a"]
    result = _cli(design, *args)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "sequential model" in result.stdout
    design.write_text("module alu(input logic a, output logic q); import alu_pkg::*; endmodule")
    result = _cli(design, *args)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "X/Z or undriven" in result.stdout


def _counter(design, reset="!rst_n", event="posedge clk", extra=""):
    design.write_text(f"""module alu(input logic clk, rst_n, enable, other_clk,
                                    output logic [3:0] q, output logic extra);
      import alu_pkg::*;
      always_ff @({event}) begin
        if ({reset}) q <= INITIAL_VALUE;
        else if (enable) q <= q == LIMIT ? INITIAL_VALUE : q + 1'b1;
      end
      {extra or "assign extra=1'b0;"}
    endmodule
    """)


def _bmc(design, package, *, depth=6, active="low", prop="q <= 4'h3"):
    return _cli(design, "--engine", "yosys-slang-bmc", "--source", str(package),
                "--clock", "clk", "--reset", "rst_n", "--reset-active", active,
                "--depth", str(depth), "--property", prop)


def _oracle(limit, reset_value, depth):
    # Exhaust all 16 initial values and all 0/1 enable traces, not the Yosys
    # encoding. One reset transition first, then depth-2 nonreset transitions.
    violations = []
    for initial, enables in product(range(16), product((0, 1), repeat=depth-2)):
        q = initial
        q = reset_value
        states = [q]
        for enable in enables:
            if enable:
                q = reset_value if q == limit else (q+1) % 16
            states.append(q)
        if any(value > 3 for value in states):
            violations.append(states)
    return violations


def test_real_bounded_package_counter_and_delayed_mutation(package_design, real_slang_yosys):
    design, package = package_design
    _counter(design)
    assert not _oracle(3, 0, 6)
    positive = _bmc(design, package)
    assert positive.returncode == 0, (positive.stdout, positive.stderr)
    assert "bounded  p0" in positive.stdout and "5 post-reset frames" in positive.stdout
    assert "proof  p0" not in positive.stdout
    # A package-constant mutation does not fail until enough actual transitions
    # take place. Both the independent exhaustive oracle and BMC must agree.
    package.write_text(package.read_text().replace("LIMIT = 4'h3", "LIMIT = 4'h4"))
    assert not _oracle(4, 0, 5)
    shallow = _bmc(design, package, depth=5)
    assert shallow.returncode == 0 and "bounded  p0" in shallow.stdout, shallow.stdout
    assert _oracle(4, 0, 6)
    negative = _bmc(design, package)
    assert negative.returncode == 1, (negative.stdout, negative.stderr)
    assert "bounded counterexample" in negative.stdout and "model found: FAIL!" in negative.stdout
    assert "0100" in negative.stdout  # real trace exposes the out-of-range state 4


def test_real_reset_polarity_and_reset_value(package_design, real_slang_yosys):
    design, package = package_design
    _counter(design, reset="rst_n")
    positive = _bmc(design, package, active="high")
    assert positive.returncode == 0 and "active-high" in positive.stdout, positive.stdout
    package.write_text(package.read_text().replace("INITIAL_VALUE = 4'h0", "INITIAL_VALUE = 4'h7"))
    assert _oracle(3, 7, 2)
    negative = _bmc(design, package, active="high", depth=2)
    assert negative.returncode == 1, (negative.stdout, negative.stderr)
    assert "bounded counterexample" in negative.stdout and "0111" in negative.stdout


def test_real_rejects_wrong_clock_model_and_asynchronous_state(package_design, real_slang_yosys):
    design, package = package_design
    for event, extra in [
        ("negedge clk", ""),
        ("posedge other_clk", ""),
        ("posedge clk or negedge rst_n", ""),
        ("posedge clk", "always_ff @(posedge other_clk) extra <= enable;"),
        ("posedge clk", "assign extra = clk;"),
    ]:
        _counter(design, event=event, extra=extra)
        result = _bmc(design, package)
        assert result.returncode == 2, (event, extra, result.stdout, result.stderr)
        assert "cannot prove" in result.stdout


def test_bmc_requires_explicit_config_and_rejects_init_and_temporal(package_design, real_slang_yosys):
    design, package = package_design
    _counter(design)
    for args in [
        ["--clock", "clk", "--reset", "rst_n", "--depth", "5"],
        ["--clock", "clk", "--reset", "rst_n", "--reset-active", "low", "--depth", "1"],
        ["--clock", "clk", "--reset", "clk", "--reset-active", "low"],
    ]:
        result = _cli(design, "--engine", "yosys-slang-bmc", "--source", str(package),
                      "--property", "q <= 3", *args)
        assert result.returncode == 2, result.stdout
    assert _bmc(design, package, prop="q |-> enable").returncode == 2
    design.write_text(design.read_text().replace("output logic [3:0] q,", "output logic [3:0] q = 0,"))
    result = _bmc(design, package)
    assert result.returncode == 2, (result.stdout, result.stderr)
    assert "initialized state" in result.stdout


def test_real_unconstrained_initial_state_does_not_fabricate_reset(package_design, real_slang_yosys):
    design, package = package_design
    design.write_text("""module alu(input logic clk, rst_n, enable, output logic [3:0] q);
       import alu_pkg::*;
       // Deliberately ignore rst_n: no reset state guarantee at all.
       always_ff @(posedge clk) if (enable) q <= q + 1'b1;
    endmodule
    """)
    result = _bmc(design, package, depth=2)
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "bounded counterexample" in result.stdout


def test_real_explicit_package_dependency_order(tmp_path, real_slang_yosys):
    first = tmp_path / "base.sv"
    second = tmp_path / "derived.sv"
    design = tmp_path / "design.sv"
    first.write_text("package base_pkg; typedef logic [3:0] word_t; localparam word_t BASE = 4'h2; endpackage")
    second.write_text("package derived_pkg; import base_pkg::*; localparam word_t MASK = BASE + 1; endpackage")
    design.write_text("module top(input logic [3:0] a, output logic [3:0] q); import derived_pkg::*; assign q = a ^ MASK; endmodule")
    args = ["--engine", "yosys-slang", "--property", "q == (a ^ 4'h3)"]
    positive = _cli(design, "--source", str(first), "--source", str(second), *args)
    assert positive.returncode == 0 and "proof  p0" in positive.stdout, (positive.stdout, positive.stderr)
    refused = _cli(design, "--source", str(second), *args)
    assert refused.returncode == 2, (refused.stdout, refused.stderr)


def test_actual_bounded_sat_counterexample_replayed_on_icarus(package_design, real_slang_yosys):
    """Use the returned SAT witness's concrete inputs in an independent RTL sim."""
    import re
    design, package = package_design
    iverilog, vvp = shutil.which("iverilog"), shutil.which("vvp")
    if not (iverilog and vvp):
        if os.environ.get("WENGOLD_REQUIRE_YOSYS_SLANG") == "1":
            pytest.fail("native Icarus and vvp required by package SAT verification job")
        pytest.skip("optional independent Icarus replay unavailable")
    _counter(design)
    healthy_text = package.read_text()
    package.write_text(healthy_text.replace("LIMIT = 4'h3", "LIMIT = 4'h4"))
    negative = _bmc(design, package)
    assert negative.returncode == 1, (negative.stdout, negative.stderr)
    values = {}
    for frame, name, value in re.findall(r"^\s*(\d+)\s+\\(q|enable|rst_n)\s+(\d+)\s+", negative.stdout, re.M):
        values[int(frame), name] = int(value)
    # Frame 1 is before the reset edge. The physical simulator samples after
    # each actual posedge, so its observations correspond to formal frames 2..6.
    expected = [values[i, "q"] for i in range(2, 7)]
    assert expected[-1] == 4
    commands = "\n".join(f"rst_n={values[i, 'rst_n']}; enable={values[i, 'enable']}; tick();"
                          for i in range(1, 6))
    tb = design.parent / "replay_tb.sv"
    tb.write_text(f"""module replay_tb;
      logic clk=0, rst_n=0, enable=0, other_clk=0;
      logic [3:0] q;
      logic extra;
      alu dut(.*);
      task tick;
        #5 clk=1;
        #1 $display("STATE %0d",q);
        #4 clk=0;
      endtask
      initial begin
        {commands}
        $finish;
      end
    endmodule
    """)
    def simulate(name):
        executable = design.parent / f"{name}.vvp"
        compile_run = subprocess.run([iverilog, "-g2012", "-s", "replay_tb", "-o", executable,
                                      package, design, tb], capture_output=True, text=True, timeout=30)
        assert compile_run.returncode == 0, (compile_run.stdout, compile_run.stderr)
        run = subprocess.run([vvp, executable], capture_output=True, text=True, timeout=30)
        assert run.returncode == 0, (run.stdout, run.stderr)
        return [int(n) for n in re.findall(r"^STATE (\d+)$", run.stdout, re.M)]
    assert simulate("mutated") == expected
    package.write_text(healthy_text)
    healthy = simulate("healthy")
    assert len(healthy) == 5 and all(value <= 3 for value in healthy)
