import subprocess

import pytest

from wengold.lean_bridge import check_lean_file, contains_sorry


def test_sorry_detection_ignores_comments_and_strings():
    assert not contains_sorry('-- sorry in comment\ntheorem t : True := by trivial')
    assert not contains_sorry('/- outer /- sorry -/ comment -/\ntheorem t : True := by trivial')
    assert not contains_sorry('def note := "the word sorry is text"')
    assert contains_sorry('theorem unfinished : True := by sorry')


def test_missing_lean_returns_actionable_status(tmp_path, monkeypatch):
    source = tmp_path / "Main.lean"
    source.write_text("theorem t : True := by trivial", encoding="utf-8")
    monkeypatch.setattr("wengold.lean_bridge.shutil.which", lambda _: None)
    result = check_lean_file(source)
    assert result["status"] == "LEAN_NOT_INSTALLED"
    assert result["accepted"] is False


def test_successful_lean_run_is_reported(monkeypatch, tmp_path):
    source = tmp_path / "Main.lean"
    source.write_text("theorem t : True := by trivial", encoding="utf-8")
    monkeypatch.setattr("wengold.lean_bridge.shutil.which", lambda _: "/usr/bin/lean")
    monkeypatch.setattr("wengold.lean_bridge.subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "ok", ""))
    result = check_lean_file(source)
    assert result["status"] == "LEAN_ACCEPTED_NO_SORRY_TOKEN"
    assert result["accepted"] is True


def test_success_with_sorry_is_not_promoted_to_clean_proof(monkeypatch, tmp_path):
    source = tmp_path / "Main.lean"
    source.write_text("theorem t : True := by sorry", encoding="utf-8")
    monkeypatch.setattr("wengold.lean_bridge.shutil.which", lambda _: "/usr/bin/lean")
    monkeypatch.setattr("wengold.lean_bridge.subprocess.run",
        lambda *a, **k: subprocess.CompletedProcess(a[0], 0, "", "warning: declaration uses sorry"))
    result = check_lean_file(source)
    assert result["status"] == "LEAN_ACCEPTED_BUT_SORRY_PRESENT"
    assert result["accepted"] is True
    assert result["has_sorry"] is True


def test_timeout_is_reported(monkeypatch, tmp_path):
    source = tmp_path / "Main.lean"
    source.write_text("theorem t : True := by trivial", encoding="utf-8")
    monkeypatch.setattr("wengold.lean_bridge.shutil.which", lambda _: "/usr/bin/lean")
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], kwargs["timeout"])
    monkeypatch.setattr("wengold.lean_bridge.subprocess.run", timeout)
    assert check_lean_file(source, timeout=1)["status"] == "LEAN_TIMEOUT"


def test_rejects_nonpositive_timeout(tmp_path):
    source = tmp_path / "Main.lean"
    source.write_text("theorem t : True := by trivial", encoding="utf-8")
    with pytest.raises(ValueError, match="positive"):
        check_lean_file(source, timeout=0)
