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


@pytest.mark.parametrize("kind,trace_status,unevaluated,unsatisfied,ok", [
    ("clean", "checked", 0, 0, True),
    ("unevaluated", "checked", 1, 0, False),
    ("unsatisfied", "checked", 0, 1, False),
    ("missing", "unavailable", None, None, False),
    ("timeout", "unavailable", None, None, False),
    ("wrong_scenario", "unrecognized", None, None, False),
    ("bad_top", "unrecognized", None, None, False),
    ("bad_concrete", "unrecognized", None, None, False),
    ("missing_step", "unrecognized", None, None, False),
    ("step_out_of_order", "unrecognized", None, None, False),
])
def test_clean_json_is_reconciled_with_trace(
        monkeypatch, model, fake_satya, kind, trace_status, unevaluated, unsatisfied, ok):
    calls = []

    def run(argv, **opts):
        calls.append(argv)
        artifact = Path(argv[-1])
        if argv[1] == "gen":
            artifact.write_text(json.dumps({
                "root_action": "test", "top_component": "pss_top", "concrete_step_count": 1,
                "steps": [{"unresolved": False, "constraints": {"satisfied": 1, "total": 1}}],
                "warnings": [],
            }), encoding="utf-8")
        else:
            assert argv[1] == "solve"
            if kind == "timeout":
                return {"ok": False, "exit_code": None, "output": "tool timed out"}
            if kind != "missing":
                root_action = "other" if kind == "wrong_scenario" else "test"
                detail = {
                    "unevaluated": "     not evaluated: expression\n",
                    "unsatisfied": "       not satisfied: expression\n",
                }.get(kind, "")
                top = "other" if kind == "bad_top" else "pss_top"
                concrete = 0 if kind == "bad_concrete" else 1
                record = "" if kind == "missing_step" else (
                    f"  {7 if kind == 'step_out_of_order' else 0}. test @ {top} [leaf]"
                    f"{' [UNRESOLVED]' if not concrete else ''}\n"
                )
                artifact.write_text(
                    "Satya scenario trace\n====================\n"
                    f"root action     : {root_action}\n"
                    f"top component   : {top}\nsteps           : 1\n"
                    f"concrete steps  : {concrete}\nwarnings        : 0\n"
                    f"\n{record}{detail}",
                    encoding="utf-8",
                )
        return {"ok": True, "exit_code": 0, "output": ""}

    monkeypatch.setattr(wb, "run_tool", run)
    report = wb.satya_run(model, "simple.pss", "gen", backend="json", action="test", seed=7)
    assert report["generated"] and report["ok"] is ok
    assert report["status"] == ("generated_unverified" if ok else "generated_inconclusive")
    assert report["scenario"]["trace_status"] == trace_status
    assert report["scenario"]["unevaluated_constraint_count"] == unevaluated
    assert report["scenario"]["unsatisfied_trace_count"] == unsatisfied
    assert calls[0][2:-4] == calls[1][2:-2] == [
        str(model / "simple.pss"), "--seed", "7", "--action", "test"]
    assert calls[0][-4:-1] == ["--backend", "json", "-o"] and calls[1][-2] == "-o"


@pytest.mark.parametrize("warning,unresolved", [(1, False), (0, True)])
def test_direct_trace_keeps_warning_or_unresolved_artifact(
        monkeypatch, model, fake_satya, warning, unresolved):
    def generate(argv, **_opts):
        assert argv[1] == "gen" and argv[-3] == "trace"
        Path(argv[-1]).write_text(
            "Satya scenario trace\n====================\n"
            "root action     : test\ntop component   : pss_top\n"
            f"steps           : 1\nconcrete steps  : {int(not unresolved)}\n"
            f"warnings        : {warning}\n"
            f"\n  0. test @ pss_top [leaf]{' [UNRESOLVED]' if unresolved else ''}\n"
            f"{'Warnings' if warning else ''}\n", encoding="utf-8",
        )
        return {"ok": True, "exit_code": 0, "output": ""}

    monkeypatch.setattr(wb, "run_tool", generate)
    report = wb.satya_run(model, "simple.pss", "gen", backend="trace")
    assert report["status"] == "generated_inconclusive"
    assert report["generated"] and not report["ok"] and report["code"]
    assert report["scenario"]["trace_status"] == "checked"
    assert report["scenario"]["partial_steps"] == int(unresolved)
    assert report["scenario"]["warning_count"] == warning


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


@pytest.mark.parametrize("backend", ["json", "trace"])
def test_real_satya_unevaluated_constraint_is_inconclusive(model, capsys, backend):
    if not shutil.which("satya"):
        if os.environ.get("WENGOLD_REQUIRE_SATYA") == "1":
            pytest.fail("required Satya executable missing")
        pytest.skip("Satya is not installed")
    from wengold.cli import main

    (model / "unevaluated.pss").write_text(
        "component pss_top { action test { rand int x; rand int y; "
        "constraint y == 5; constraint x in [1, MISSING_ENUM_ITEM, 3]; }; };\n",
        encoding="utf-8",
    )
    assert main(["satya", "gen", "unevaluated.pss", "--root", str(model),
                 "--backend", backend, "--action", "test", "--seed", "7"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "generated_inconclusive"
    assert report["generated"] and not report["ok"]
    assert report["scenario"]["partial_steps"] == report["scenario"]["warning_count"] == 0
    assert report["scenario"]["trace_status"] == "checked"
    assert report["scenario"]["unevaluated_constraint_count"] >= 1
    if backend == "json":
        assert json.loads(report["code"])["steps"][0]["constraints"] == {"satisfied": 1, "total": 1}
    else:
        assert "not evaluated:" in report["code"]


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


@pytest.mark.parametrize("kwargs", [
    {"axes": ["--out=/tmp/escape"]}, {"axes": ["test.value=bins"]},
    {"axes": ["test.value=1,1"]}, {"axes": ["test.value=9223372036854775808"]},
    {"axes": ["test.a=1,2,3,4", "test.b=1,2,3,4", "test.c=1,2,3,4,5"]},
    {"tries": 9}, {"skews": (1001,)},
])
def test_campaign_rejects_unbounded_or_injected_options(model, kwargs):
    with pytest.raises(ValueError):
        wb.satya_run(model, "simple.pss", "campaign", **kwargs)


@pytest.mark.parametrize("operation", ["run", "campaign"])
def test_new_operations_reject_escape_and_flags(model, operation):
    with pytest.raises(ValueError):
        wb.satya_run(model, "../escape.pss", operation)
    with pytest.raises(ValueError):
        wb.satya_run(model, "simple.pss", operation, action="--out")
    (model / "bad.psf").write_text("-pss ../escape.pss\n")
    with pytest.raises(ValueError):
        wb.satya_run(model, "bad.psf", operation)


def test_campaign_missing_manifest_is_failure(model, fake_satya, monkeypatch):
    monkeypatch.setattr(wb, "run_tool", lambda *a, **kw: {"ok": True, "exit_code": 0, "output": ""})
    report = wb.satya_run(model, "simple.pss", "campaign")
    assert report["status"] == "campaign_failed" and not report["ok"]


def test_real_satya_native_run_and_campaign(model, capsys):
    if not shutil.which("satya"):
        if os.environ.get("WENGOLD_REQUIRE_SATYA") == "1":
            pytest.fail("required Satya executable missing")
        pytest.skip("Satya is not installed")
    from wengold.cli import main

    (model / "native.pss").write_text('''
    import std_pkg::*;
    component pss_top {
      action test { int result; exec body { result = 6; message("native=%d", result); } };
    };
    ''')
    assert main(["satya", "run", "native.pss", "--root", str(model), "--seed", "7"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "runtime_completed" and "native=6" in report["trace"]
    (model / "native.pss").write_text('''
    import std_pkg::*;
    component pss_top { action test { exec body { fatal("model failure"); } }; };
    ''')
    assert main(["satya", "run", "native.pss", "--root", str(model)]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "runtime_failed"

    args = ["satya", "campaign", "simple.pss", "--root", str(model),
            "--action", "test", "--tries", "2"]
    assert main([*args, "--axis", "test.value=1,3"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "campaign_generated_unverified"
    assert (report["planned"], report["requested"], report["unfilled"]) == (2, 2, 0)
    assert set(report["artifacts"]) == set(wb._SATYA_CAMPAIGN_ARTIFACTS)
    manifest = json.loads(report["artifacts"]["manifest.json"]["code"])
    assert manifest["planned"] == 2
    assert not any(p.name.startswith("campaign") for p in model.iterdir())
    assert main([*args, "--axis", "test.value=4"]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["status"] == "campaign_inconclusive" and report["unfilled"] == 1
