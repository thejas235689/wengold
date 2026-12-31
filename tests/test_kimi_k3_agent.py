"""Local K3 process protocol and UI routing tests; no actual checkpoint is loaded."""
import os
from pathlib import Path

import pytest

from wengold.agent.llm import KimiK3CLIModel, LLMUnavailable, from_env, probe
from wengold.ai_workbench import list_models, model_client


def fake_k3(tmp_path, monkeypatch):
    binary = tmp_path / "fake-k3"
    binary.write_text("""#!/usr/bin/env python3
import json, os, pathlib, sys
args = sys.argv[1:]
if os.environ.get("FAKE_K3_EXIT"):
    print("private reasoning or prompt must not surface", file=sys.stderr)
    sys.exit(int(os.environ["FAKE_K3_EXIT"]))
if "--chat" in args:
    assert "--incremental" in args and "--thinking-effort" in args and "high" in args
    assert "--system" not in args and "--prompt-file" not in args
    path = pathlib.Path(args[args.index("--history")+1])
    records = [json.loads(line) for line in path.read_text().splitlines()]
    assert records[-1]["role"] == "user"
    assert "Draft an AXI" not in " ".join(args)
    assert sys.stdin.read() == "/exit\\n"
    if os.environ.get("FAKE_K3_MALFORMED"):
        path.write_text("bad JSON")
    elif not os.environ.get("FAKE_K3_NO_ASSISTANT"):
        content = "K3 response: " + " ".join(r["content"] for r in records)
        if os.environ.get("FAKE_K3_MUTATE"):
            records[0]["content"] = "other prompt"
        records.append({"role": "assistant", "content": content,
                        "reasoning_content": "internal chain must not be returned"})
        path.write_text("".join(json.dumps(record)+"\\n" for record in records))
else:
    assert "--prompt-file" in args
    path = pathlib.Path(args[args.index("--out")+1])
    path.write_text(json.dumps({"generated_text": "plain continuation",
        "layers_requested": 92, "layers_completed": 92,
        "expert_drops": int(os.environ.get("FAKE_K3_EXPERT_DROPS", "0"))}))
""")
    binary.chmod(0o755)
    model_dir, trunk_dir = tmp_path / "model", tmp_path / "trunk"
    model_dir.mkdir()
    trunk_dir.mkdir()
    for key, value in {"WENGOLD_K3_BIN": binary, "WENGOLD_K3_MODEL_DIR": model_dir,
                       "WENGOLD_K3_TRUNK_DIR": trunk_dir, "WENGOLD_K3_TOK_DIR": model_dir,
                       "WENGOLD_LLM_MODEL": "kimi-k3-in-c", "WENGOLD_LLM_BACKEND": "kimi-k3-cli",
                       "WENGOLD_K3_MODE": "chat"}.items():
        monkeypatch.setenv(key, str(value))
    return binary, model_dir, trunk_dir


def client(paths, *, mode="chat"):
    binary, model_dir, trunk_dir = paths
    return KimiK3CLIModel(str(binary), str(model_dir), str(trunk_dir),
                          max_tokens=64, timeout=5, mode=mode)


def test_kimi_official_chat_protocol_and_response_only(tmp_path, monkeypatch):
    model = client(fake_k3(tmp_path, monkeypatch))
    answer = model.ask("Draft an AXI assertion", system="Use supplied facts")
    assert answer == "K3 response: Use supplied facts Draft an AXI assertion"
    assert "internal chain" not in answer
    assert model.calls == 1


@pytest.mark.parametrize("flag,message", [
    ("FAKE_K3_NO_ASSISTANT", "did not complete an assistant turn"),
    ("FAKE_K3_MALFORMED", "valid JSONL"),
    ("FAKE_K3_MUTATE", "exact input history"),
])
def test_kimi_rejects_incomplete_malformed_or_mutated_chat(tmp_path, monkeypatch, flag, message):
    model = client(fake_k3(tmp_path, monkeypatch))
    monkeypatch.setenv(flag, "1")
    with pytest.raises(LLMUnavailable, match=message):
        model.ask("test")


def test_kimi_nonzero_exit_does_not_expose_console_reasoning(tmp_path, monkeypatch):
    model = client(fake_k3(tmp_path, monkeypatch))
    monkeypatch.setenv("FAKE_K3_EXIT", "5")
    with pytest.raises(LLMUnavailable, match="exited 5") as error:
        model.ask("test")
    assert "private reasoning" not in str(error.value)


def test_kimi_raw_legacy_retains_checks_and_refuses_engineering_instructions(tmp_path, monkeypatch):
    model = client(fake_k3(tmp_path, monkeypatch), mode="raw")
    assert model.ask("raw") == "plain continuation"
    with pytest.raises(LLMUnavailable, match="raw completion"):
        model.draft_rtl("an RTL spec")
    monkeypatch.setenv("FAKE_K3_EXPERT_DROPS", "1")
    with pytest.raises(LLMUnavailable, match="expert load drops"):
        model.ask("raw")


def test_kimi_workbench_env_and_probe_route_to_local_cli(tmp_path, monkeypatch):
    fake_k3(tmp_path, monkeypatch)
    assert isinstance(from_env(), KimiK3CLIModel)
    model = model_client("kimi-k3-cli", "", "kimi-k3-in-c", 5)
    assert model.ask("hello") == "K3 response: hello"
    assert probe(backend="kimi-k3-cli").endpoint == "local executable"
    assert list_models("kimi-k3-cli", "") == ["kimi-k3-in-c"]
    with pytest.raises(ValueError, match="select the"):
        model_client("kimi-k3-cli", "", "wrong-model")
    monkeypatch.setenv("WENGOLD_K3_TOK_DIR", str(tmp_path / "absent"))
    with pytest.raises(LLMUnavailable, match="not configured"):
        probe(backend="kimi-k3-cli")


def test_missing_local_checkpoint_paths_are_refused():
    with pytest.raises(LLMUnavailable, match="WENGOLD_K3_MODEL_DIR"):
        KimiK3CLIModel().ask("test")


def test_native_kimi_preset_is_local_and_switches_to_cloud_only_explicitly(tmp_path, monkeypatch, desktop_qapplication):
    pytest.importorskip("PyQt6")
    from PyQt6 import QtCore, QtWidgets
    from wengold.native_model import model_controls
    from wengold.qwen_cloud import QWEN_BACKEND
    fake_k3(tmp_path, monkeypatch)
    app = desktop_qapplication
    backend, endpoint, model, buttons = model_controls(QtCore, QtWidgets, "test")
    assert backend.currentText() == "kimi-k3-cli"
    assert endpoint.text() == "" and not endpoint.isEnabled()
    assert model.text() == "kimi-k3-in-c"
    backend.setCurrentText(QWEN_BACKEND)
    assert endpoint.isEnabled()
    backend.setCurrentText("kimi-k3-cli")
    assert endpoint.text() == "" and not endpoint.isEnabled()
    assert model.text() == "kimi-k3-in-c"
    app.processEvents()
