"""Satya adapter regression and opt-in real-binary acceptance."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from wengold import ai_workbench as wb

PSS = "component pss_top { action test { rand int in [1..3] value; }; };\n"


@pytest.fixture
def model(tmp_path):
    (tmp_path / "simple.pss").write_text(PSS, encoding="utf-8")
    return tmp_path


@pytest.fixture
def fake_satya(monkeypatch):
    monkeypatch.setattr(wb.shutil, "which", lambda name: "/fake/satya")


@pytest.mark.parametrize("payload", [None, b"", b"  \n"])
def test_exit_zero_without_nonempty_artifact_is_failure(monkeypatch, model, fake_satya, payload):
    def run(argv, **_opts):
        if payload is not None:
            Path(argv[-1]).write_bytes(payload)
        return {"ok": True, "exit_code": 0, "output": ""}
    monkeypatch.setattr(wb, "run_tool", run)
    result = wb.satya_generate_uvm(model, "simple.pss")
    assert not result["ok"] and result["status"] == "generation_failed"
    assert result["exit_code"] == 0


@pytest.mark.parametrize("partial,warnings", [(True, []), (False, ["unknown expression"])])
def test_json_scenario_warning_or_partial_step_is_inconclusive(
        monkeypatch, model, fake_satya, partial, warnings):
    def run(argv, **_opts):
        Path(argv[-1]).write_text(json.dumps({
            "steps": [{"unresolved": partial, "constraints": {"satisfied": 0, "total": 0}}],
            "warnings": warnings,
        }), encoding="utf-8")
        return {"ok": True, "exit_code": 0, "output": ""}
    monkeypatch.setattr(wb, "run_tool", run)
    result = wb.satya_run(model, "simple.pss", "gen", backend="json")
    assert result["generated"] and not result["ok"]
    assert result["status"] == "generated_inconclusive"


def test_invalid_json_is_failure(monkeypatch, model, fake_satya):
    def run(argv, **_opts):
        Path(argv[-1]).write_bytes(b"not JSON")
        return {"ok": True, "exit_code": 0, "output": ""}
    monkeypatch.setattr(wb, "run_tool", run)
    assert wb.satya_run(model, "simple.pss", "gen", backend="json")["status"] == "generation_failed"


def test_project_file_expands_only_checked_members(monkeypatch, model, fake_satya):
    seen = []
    def run(argv, **opts):
        seen.append((argv, opts))
        return {"ok": True, "exit_code": 0, "output": ""}
    monkeypatch.setattr(wb, "run_tool", run)
    manifest = model / "project.psf"
    manifest.write_text('# Test\n-pss "simple.pss"\n', encoding="utf-8")
    assert wb.satya_check(model, manifest.name)["status"] == "check_pass"
    assert seen[0][0] == ["/fake/satya", "check", str(model / "simple.pss")]
    for name in ("../escape.pss", "/etc/escape.pss"):
        manifest.write_text(f"-pss {name}\n", encoding="utf-8")
        with pytest.raises(ValueError):
            wb.satya_check(model, manifest.name)
    assert len(seen) == 1


def test_absent_satya_is_not_success(monkeypatch, model):
    monkeypatch.setattr(wb.shutil, "which", lambda name: None)
    assert wb.satya_check(model, "simple.pss")["status"] == "unavailable"


@pytest.mark.parametrize("kwargs", [{"seed": -1}, {"seed": 2**64}, {"backend": "--out"},
                                    {"action": "--seed"}])
def test_arguments_are_validated(model, kwargs):
    with pytest.raises(ValueError):
        wb.satya_run(model, "simple.pss", "gen", **kwargs)


def test_cli_uses_adapter(model, monkeypatch, capsys):
    from wengold.cli import main
    monkeypatch.setattr(wb, "satya_run", lambda *a, **kw: {
        "ok": False, "generated": True, "status": "generated_inconclusive"})
    assert main(["satya", "gen", "simple.pss", "--root", str(model)]) == 3
    assert json.loads(capsys.readouterr().out)["generated"]


def test_real_satya_cli_backends_and_seed(model):
    if not shutil.which("satya"):
        if os.environ.get("WENGOLD_REQUIRE_SATYA") == "1":
            pytest.fail("required Satya executable missing")
        pytest.skip("Satya is not installed")
    from wengold.cli import main
    assert main(["satya", "check", "simple.pss", "--root", str(model)]) == 0
    for operation in ("parse", "solve", "backends", "demo"):
        assert wb.satya_run(model, "simple.pss", operation)["ok"]
    for backend in wb.SATYA_BACKENDS:
        result = wb.satya_run(model, "simple.pss", "gen", backend=backend, action="test", seed=7)
        assert result["status"] == "generated_unverified", result
        assert not result["truncated"]
        assert result["sha256"] == hashlib.sha256(result["code"].encode()).hexdigest()
        assert result["code"].strip()
        if backend == "json":
            data = json.loads(result["code"])
            assert data["root_action"].split("::")[-1] == "test"
            assert data["steps"] and data["steps"][0]["fields"]["value"] in (1, 2, 3)
            repeat = wb.satya_run(model, "simple.pss", "gen", backend="json", action="test", seed=7)
            assert result["sha256"] == repeat["sha256"]
        if backend == "bench":
            compile(result["code"], result["filename"], "exec")
        if backend == "c" and shutil.which("cc"):
            subprocess.run(["cc", "-x", "c", "-fsyntax-only", "-"], input=result["code"],
                           text=True, check=True, timeout=15)
    (model / "broken.pss").write_text("component {", encoding="utf-8")
    assert not wb.satya_check(model, "broken.pss")["ok"]


def test_real_satya_scenario_drives_a_selfchecking_rtl_simulation(model):
    missing = [name for name in ("satya", "iverilog", "vvp") if not shutil.which(name)]
    if missing:
        if os.environ.get("WENGOLD_REQUIRE_SATYA") == "1":
            pytest.fail("required tools missing: " + ", ".join(missing))
        pytest.skip("missing: " + ", ".join(missing))
    result = wb.satya_run(model, "simple.pss", "gen", backend="json", action="test", seed=7)
    assert result["status"] == "generated_unverified", result
    scenario = json.loads(result["code"])
    cycles = scenario["steps"][0]["fields"]["value"]
    assert 1 <= cycles <= 3
    dut = """
module counter(input clk, input reset, input enable, output reg [3:0] count);
always @(posedge clk)
    if (reset) count <= 0;
    else if (enable) count <= count + 1;
endmodule
"""
    tb = """
module tb;
reg clk = 0, reset = 1, enable = 0;
wire [3:0] count;
counter dut(clk, reset, enable, count);
always #5 clk = ~clk;
initial begin
    @(negedge clk);
    if (count !== 0) $fatal(1, "reset");
    reset = 0; enable = 1;
    repeat (CYCLES) @(negedge clk);
    if (count !== CYCLES) $fatal(1, "wrong count");
    enable = 0;
    @(negedge clk);
    if (count !== CYCLES) $fatal(1, "wrong hold");
    $display("PASS: Satya stimulus");
    $finish;
end
endmodule
""".replace("CYCLES", str(cycles))
    (model / "tb.sv").write_text(tb, encoding="utf-8")
    report = wb.validate_rtl(dut, model, "tb.sv", "tb")
    assert report["simulation"] == "exit_zero", report
    assert "PASS: Satya stimulus" in report["evidence"][-1]["output"]
    broken = wb.validate_rtl(dut.replace("count + 1", "count"), model, "tb.sv", "tb")
    assert broken["simulation"] == "fail", broken
