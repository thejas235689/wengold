import io
from argparse import Namespace
from threading import Event

from wengold import wave
from wengold.cli import cmd_learn

VCD = (
    b"$timescale 1ns $end\n$scope module top $end\n"
    b"$var wire 1 ! clk $end\n$upscope $end\n"
    b"$enddefinitions $end\n#0\n0!\n#5\n1!\n#10\n0!\n"
)


class StubConverter:
    def __init__(self, payload, status):
        self.stdout = io.BytesIO(payload)
        self.status = status
        self.killed = False

    def poll(self):
        return self.status

    def wait(self):
        return self.status

    def kill(self):
        self.killed = True
        self.status = -1

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stdout.close()


def run_learn(path):
    return cmd_learn(Namespace(task="waveform", path=str(path), show=3))


def fake_converter(monkeypatch, payload, status):
    stub = StubConverter(payload, status)
    calls = []

    def launch(argv, **opts):
        calls.append((argv, opts))
        return stub

    monkeypatch.setattr(wave.shutil, "which", lambda _: "fst2vcd")
    monkeypatch.setattr(wave.subprocess, "Popen", launch)
    return stub, calls


def test_fst_waveform_learning_matches_vcd_features(tmp_path, monkeypatch, capsys):
    fst = tmp_path / "trace with spaces.FST"
    fst.write_bytes(b"FST binary fixture")
    vcd = tmp_path / "trace.vcd"
    vcd.write_bytes(VCD)
    _, calls = fake_converter(monkeypatch, VCD, 0)
    assert run_learn(vcd) == 0
    expected = capsys.readouterr().out
    assert run_learn(fst) == 0
    assert capsys.readouterr().out == expected
    assert "1 signal(s)" in expected and "top.clk" in expected
    argv, opts = calls[0]
    assert argv == ["fst2vcd", "-f", str(fst.resolve())]
    assert not opts.get("shell", False)


def test_fst_without_optional_converter_refuses_instead_of_empty_success(tmp_path, monkeypatch, capsys):
    fst = tmp_path / "trace.fst"
    fst.write_bytes(b"FST binary fixture")
    monkeypatch.setattr(wave.shutil, "which", lambda _: None)
    assert run_learn(fst) == 2
    out = capsys.readouterr().out
    assert "fst2vcd on PATH" in out
    assert "0 signal(s)" not in out


def test_fst_failed_or_empty_converter_refused(tmp_path, monkeypatch, capsys):
    fst = tmp_path / "broken.fst"
    fst.write_bytes(b"FST binary fixture")
    for payload, status, complaint in (
        (VCD, 3, "exit 3"),
        (b"", 0, "no usable waveform samples"),
    ):
        fake_converter(monkeypatch, payload, status)
        assert run_learn(fst) == 2
        assert complaint in capsys.readouterr().out


def test_fst_expansion_limit_kills_converter(tmp_path, monkeypatch, capsys):
    fst = tmp_path / "expansion.fst"
    fst.write_bytes(b"FST binary fixture")
    stub, _ = fake_converter(monkeypatch, VCD, None)
    monkeypatch.setattr(wave, "_FST_MAX_VCD_BYTES", 32)
    assert run_learn(fst) == 2
    assert stub.killed
    assert "decoded VCD limit" in capsys.readouterr().out


def test_fst_timeout_kills_converter(tmp_path, monkeypatch, capsys):
    fst = tmp_path / "slow.fst"
    fst.write_bytes(b"FST binary fixture")
    stub, _ = fake_converter(monkeypatch, b"", None)
    stopped = Event()
    original_kill = stub.kill

    def kill():
        original_kill()
        stopped.set()

    class BlockingOutput:
        def read(self, _count):
            assert stopped.wait(5), "watchdog did not stop the converter"
            return b""

        def close(self):
            pass

    stub.stdout = BlockingOutput()
    stub.kill = kill
    monkeypatch.setattr(wave, "_FST_TIMEOUT", 0.01)
    assert run_learn(fst) == 2
    assert stub.killed
    assert "timed out" in capsys.readouterr().out
