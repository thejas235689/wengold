"""Local AI workbench safety and evidence tests. No actual LLM required."""
import shutil
import pytest

from wengold.ai_prompts import PROFILES, make_prompt
from wengold.ai_workbench import (
    model_client, generate, validate_rtl, satya_check,
    satya_generate_uvm, rustdv_unit_check,
)


def test_all_requested_disciplines_have_nonempty_prompts():
    expected = {"RTL Design", "SystemVerilog DV", "UVM",
                "Portable Stimulus / Satya", "RustDV", "Formal Verification",
                "DFT", "Power-Aware Design", "Power-Aware Verification",
                "Physical Design", "Physical Verification",
                "Analog Design", "Analog Verification",
                "Layout Design", "Layout Verification"}
    assert expected == set(PROFILES)
    for key in expected:
        system, question = make_prompt(key, "review my block")
        assert "DRAFT" in system and "review my block" in question
    with pytest.raises(ValueError):
        make_prompt("nonexistent", "x")
    with pytest.raises(ValueError):
        make_prompt("RTL Design", "")


def test_only_loopback_model_endpoints_are_accepted():
    for url in ("http://example.com:11434", "https://127.0.0.1:11434",
                "http://localhost.evil.org:11434", "http://user:pass@localhost:11434"):
        with pytest.raises(ValueError):
            model_client("ollama", url, "model")
    assert model_client("ollama", "http://127.0.0.1:11434", "model").model == "model"


def test_generated_rtl_is_always_a_draft(monkeypatch):
    from wengold import ai_workbench
    class Dummy:
        def _require_instruction_following(self, *_): pass
        def ask(self, *_args, **_kwargs): return "module demo; endmodule"
        def unfence(self, x): return x
    monkeypatch.setattr(ai_workbench, "model_client", lambda *_: Dummy())
    out = generate("RTL Design", "counter", "ollama", "http://127.0.0.1:11434", "fake")
    assert out["status"] == "draft"
    assert out["validation"] == "not run"
    assert out["text"].startswith("module")


def test_no_simulation_can_be_claimed_without_testbench(tmp_path):
    result = validate_rtl("module demo; endmodule\n", tmp_path)
    if shutil.which("iverilog"):
        assert result["syntax"] == "pass"
        assert result["status"] == "syntax_checked"
    else:
        assert result["status"] == "draft"
        assert result["syntax"] == "not_run"
    assert result["simulation"] == "not_run"


@pytest.mark.skipif(not (shutil.which("iverilog") and shutil.which("vvp")),
                    reason="Icarus not installed")
def test_real_counter_with_selfchecking_tb_and_failing_tb(tmp_path):
    rtl = """module counter4(input logic clk,rst_n,en,output logic [3:0] count);
always_ff @(posedge clk or negedge rst_n)
if (!rst_n) count <= 0; else if (en) count <= count + 1;
endmodule"""
    (tmp_path / "tb.sv").write_text("""module tb;
reg clk=0,rst_n=0,en=0; wire [3:0] count;
counter4 dut(clk,rst_n,en,count);
always #5 clk=~clk;
initial begin
#12; rst_n=1; en=1; #10;
if (count !== 1) $fatal(1,"FAIL: count wrong");
$display("PASS"); $finish;
end
endmodule""")
    report = validate_rtl(rtl, tmp_path, "tb.sv", "tb")
    assert report["status"] == "simulation_completed"
    assert report["simulation"] == "exit_zero"
    assert "Not signoff" in report["note"]
    broken = rtl.replace("count <= count + 1", "count <= count")
    fail = validate_rtl(broken, tmp_path, "tb.sv", "tb")
    assert fail["status"] == "failed"
    assert fail["simulation"] == "fail"


def test_satya_and_rustdv_adapters_refuse_unsafe_paths(tmp_path):
    (tmp_path / "test.pss").write_text("component c {};")
    with pytest.raises(ValueError):
        satya_check(tmp_path, "../test.pss")
    with pytest.raises(ValueError):
        satya_generate_uvm(tmp_path, "../test.pss")
    with pytest.raises(ValueError):
        rustdv_unit_check(tmp_path, "../rustdv")
    with pytest.raises(ValueError):
        rustdv_unit_check(tmp_path, "nonexistent")



def test_real_inference_path_is_required_for_connection(monkeypatch):
    from wengold import ai_workbench
    class Model:
        def ask(self, prompt, system=""):
            assert "ready" in prompt
            return "ready"
    monkeypatch.setattr(ai_workbench, "list_models", lambda *_: ["qwen:7b"])
    monkeypatch.setattr(ai_workbench, "model_client", lambda *_args, **_kwargs: Model())
    connected = ai_workbench.test_connection("ollama", "http://127.0.0.1:11434", "qwen:7b")
    assert connected["ok"] and connected["status"] == "responding"
    missing = ai_workbench.test_connection("ollama", "http://127.0.0.1:11434", "absent")
    assert not missing["ok"] and missing["status"] == "model_missing"



def test_rustdv_simulator_requires_real_script_and_pass_marker(tmp_path, monkeypatch):
    from wengold import ai_workbench
    checkout = tmp_path / "rustdv"
    (checkout / "sim").mkdir(parents=True)
    (checkout / "sim" / "run_rustdv.sh").write_text("#!/bin/sh\nexit 0\n")
    monkeypatch.setattr(ai_workbench.shutil, "which",
                        lambda name: "/bin/bash" if name == "bash" else None)
    monkeypatch.setattr(ai_workbench, "run_tool",
                        lambda *_args, **_kwargs: {
                            "ok": True, "exit_code": 0, "output": "0 mismatches"
                        })
    inconclusive = ai_workbench.rustdv_simulate(tmp_path, "rustdv")
    assert not inconclusive["ok"]
    assert inconclusive["status"] == "regression_failed_or_unconfirmed"
    monkeypatch.setattr(ai_workbench, "run_tool",
                        lambda *_args, **_kwargs: {
                            "ok": True, "exit_code": 0,
                            "output": "REGRESSION: PASS"
                        })
    positive = ai_workbench.rustdv_simulate(tmp_path, "rustdv")
    assert positive["status"] == "script_reported_pass"
    assert positive["ok"]
    with pytest.raises(ValueError):
        ai_workbench.rustdv_simulate(tmp_path, "../../outside")


def test_real_model_smoke_requires_configuration(monkeypatch, tmp_path):
    import importlib.util
    from pathlib import Path
    script = Path(__file__).resolve().parents[1] / "tools" / "verify-local-ai-stack.py"
    spec = importlib.util.spec_from_file_location("smoke_llm_stack", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.delenv("WENGOLD_LLM_MODEL", raising=False)
    assert module.main(["--project", str(tmp_path),
                        "--output", str(tmp_path / "evidence.json")]) == 2


def test_native_satya_campaign_controls_and_worker(tmp_path, monkeypatch):
    import os
    import time
    import json
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QtWidgets = pytest.importorskip("PyQt6.QtWidgets")
    from PyQt6 import QtCore, QtGui
    from wengold import native_ai

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    calls = []
    def mock_run(root, model, operation, **kw):
        calls.append((model, operation, kw))
        return {"ok": True, "status": "campaign_generated_unverified",
                "artifacts": {"manifest.json": {"code": '{"planned": 2}', "sha256": "x"}}}
    monkeypatch.setattr(native_ai, "satya_run", mock_run)
    page = native_ai.create_ai_tab(str(tmp_path), QtCore, QtGui, QtWidgets)
    def find(cls, name):
        return page.findChild(cls, name)
    operation = find(QtWidgets.QComboBox, "aiSatyaOperation")
    assert operation.findText("run") >= 0
    axes = find(QtWidgets.QLineEdit, "aiSatyaAxes")
    assert not axes.isEnabled()
    operation.setCurrentText("campaign")
    assert axes.isEnabled()
    find(QtWidgets.QLineEdit, "aiSatyaModel").setText("model.pss")
    axes.setText("test.value=1,3")
    find(QtWidgets.QLineEdit, "aiSatyaSkews").setText("-2,0,2")
    find(QtWidgets.QSpinBox, "aiSatyaTries").setValue(2)
    button = find(QtWidgets.QPushButton, "aiSatyaRun")
    button.click()
    preview = find(QtWidgets.QPlainTextEdit, "aiArtifactPreview")
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        app.processEvents()
        if preview.toPlainText() == '{"planned": 2}' and not any(
                thread.isRunning() for thread in page.findChildren(QtCore.QThread)):
            break
        time.sleep(0.01)
    assert calls and calls[0][0:2] == ("model.pss", "campaign")
    assert calls[0][2]["axes"] == ("test.value=1,3",)
    assert calls[0][2]["skews"] == (-2, 0, 2)
    assert calls[0][2]["tries"] == 2
    assert preview.toPlainText() == '{"planned": 2}'
    assert json.loads(find(QtWidgets.QPlainTextEdit, "aiEvidence").toPlainText())["status"] == "campaign_generated_unverified"
    page.close()
