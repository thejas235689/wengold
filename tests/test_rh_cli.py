"""Exercise the public learn command without PyQt6 or model endpoints."""
import json
from wengold.cli import main


def test_rh_cli_no_project(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["learn", "rh", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["rh_status"] == "UNPROVEN"
    assert len(result["predictions"]) == 25
    assert not list(tmp_path.iterdir())


def test_rh_cli_input(tmp_path, capsys):
    data = tmp_path / "observed.json"
    data.write_text(json.dumps(list(range(1, 81))))
    assert main(["learn", "rh", str(data), "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert "unverified" in report["source"]
    assert report["metrics"]["ridge"]["mae"] == 0
    for text in ("null", '{"sample": 42}', "[14,10,9]", "xxx", "0" * 1_000_001):
        data.write_text(text)
        assert main(["learn", "rh", str(data)]) == 2
        result = capsys.readouterr()
        assert not result.out and "wengold learn rh" in result.err
