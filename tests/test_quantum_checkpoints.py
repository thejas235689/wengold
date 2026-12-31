"""Independent checkpoint, real incremental execution and provider-shot tests."""
import os
import time

import pytest

from quantum.backends.base import BackendUnavailable, SimulationResult
from quantum.core.circuit_ir import Circuit, Operation
from quantum.service import debugger as dbg

@pytest.fixture(autouse=True)
def clean_cache():
    dbg.clear_debug_checkpoint_cache()
    yield
    dbg.clear_debug_checkpoint_cache()


class FakeBackend:
    name = "fake"
    cache_identity = "fake-exact-v1"
    def __init__(self):
        self.calls = []
    def run(self, circuit, *, shots, seed):
        self.calls.append(tuple(op.id for op in circuit.operations))
        return SimulationResult("fake", self.name, "COMPLETED",
                                statevector=[[1, 0], [0, 0]], probabilities={"0": 1.0})


def program(gate="H", metadata=None):
    return Circuit("small", 1, (Operation("a", gate, (0,)),), metadata=metadata or {})


def bell():
    return Circuit("shot", 2, (
        Operation("h", "H", (0,)), Operation("cx", "CNOT", (1,), (0,)),
        Operation("m0", "MEASURE", (0,), classical_bits=(1,)),
        Operation("reset", "RESET", (0,)),
        Operation("m1", "MEASURE", (1,), classical_bits=(0,)),
    ), num_clbits=2)


def actual_backend(name):
    from quantum.backends import create_backend
    if name != "quest":
        pytest.importorskip(name)
        if name == "qiskit":
            pytest.importorskip("qiskit_aer")
    try:
        return create_backend(name)
    except BackendUnavailable:
        if name in os.getenv("WENGOLD_REQUIRED_QUANTUM_BACKENDS", "").split(","):
            pytest.fail(f"required {name} is unavailable")
        pytest.skip(f"optional {name} backend not available")


def test_cache_reuses_exact_prefixes_across_stable_adapters_and_is_immutable():
    first = FakeBackend()
    trace = dbg.build_debug_trace(program(), first)
    assert trace.execution_mode == "prefix" and first.calls == [(), ("a",)]
    trace.snapshot(1).probabilities["0"] = 0
    second = FakeBackend()
    reused = dbg.build_debug_trace(program(), second)
    assert reused.execution_mode == "cache" and reused.cache_hits == 2 and not second.calls
    assert reused.snapshot(1).probabilities == {"0": 1.0}
    assert reused.snapshot(1).execution_time_ms is None
    assert dbg.debug_checkpoint_cache_info()["hits"] == 2


def test_cache_invalidation_on_seed_gate_metadata_and_bypass():
    engine = FakeBackend()
    dbg.build_debug_trace(program(), engine, seed=7)
    dbg.build_debug_trace(program("X"), engine, seed=7)
    assert engine.calls == [(), ("a",), ("a",)]
    dbg.build_debug_trace(program(), engine, seed=8)
    dbg.build_debug_trace(program(metadata={"mode": "new"}), engine, seed=7)
    assert len(engine.calls) == 7
    baseline = dbg.debug_checkpoint_cache_info()
    dbg.build_debug_trace(program(), engine, use_cache=False)
    assert len(engine.calls) == 9 and dbg.debug_checkpoint_cache_info() == baseline
    dbg.build_debug_trace(program(), engine, seed=None)
    assert len(engine.calls) == 11 and dbg.debug_checkpoint_cache_info() == baseline


def test_unknown_identity_opaque_metadata_and_cache_byte_budget(monkeypatch):
    backend = FakeBackend()
    backend.cache_identity = None
    dbg.build_debug_trace(program(), backend)
    dbg.build_debug_trace(program(), backend)
    assert len(backend.calls) == 4 and dbg.debug_checkpoint_cache_info()["size"] == 0
    backend.cache_identity = "stable"
    opaque = program(metadata={"opaque": object()})
    dbg.build_debug_trace(opaque, backend)
    assert dbg.debug_checkpoint_cache_info()["size"] == 0
    monkeypatch.setattr(dbg, "_CACHE_MAX_BYTES", 1800)
    monkeypatch.setattr(dbg, "_CACHE_MAX_ENTRIES", 2)
    dbg.build_debug_trace(program(), backend)
    info = dbg.debug_checkpoint_cache_info()
    assert info["size"] == 1 and 0 < info["estimated_bytes"] <= info["max_bytes"]
    assert info["evictions"] == 1
    dbg.clear_debug_checkpoint_cache()
    assert dbg.debug_checkpoint_cache_info()["estimated_bytes"] == 0


def test_incremental_bad_snapshot_never_publishes_partial_cache():
    class Broken(FakeBackend):
        def run_incremental(self, circuit, *, seed):
            return [self.run(circuit, shots=1, seed=seed),
                    SimulationResult("bad", self.name, "COMPLETED", statevector=[[1, 0], [0, 0]],
                                     probabilities={"1": 1})]
    with pytest.raises(dbg.QuantumDebugError, match="probabilities"):
        dbg.build_debug_trace(program(), Broken())
    assert dbg.debug_checkpoint_cache_info()["size"] == 0


def test_actual_aer_single_execution_matches_independent_ideal_complex_swap():
    engine = actual_backend("qiskit")
    from qiskit_aer import AerSimulator
    from quantum.service.trajectory import build_shot_trajectory
    calls = []

    class CountedAer(AerSimulator):
        def run(self, *args, **kwargs):
            calls.append(1)
            return super().run(*args, **kwargs)
    engine._sim_type = CountedAer
    c = Circuit("asymmetric", 3, (
        Operation("x2", "X", (2,)), Operation("h", "H", (0,)),
        Operation("s", "S", (0,)), Operation("swap", "SWAP", (2, 1)),
        Operation("cx", "CNOT", (0,), (1,)),
    ))
    trace = dbg.build_debug_trace(c, engine, use_cache=False)
    ideal = build_shot_trajectory(c)
    assert trace.execution_mode == "incremental" and len(calls) == 1
    assert [s.operation_id for s in trace.snapshots] == [s.operation_id for s in ideal.snapshots]
    for reference, candidate in zip(ideal.snapshots, trace.snapshots):
        assert dbg.compare_statevectors(reference.statevector, candidate.statevector).fidelity == pytest.approx(1)
        assert candidate.probabilities == pytest.approx(
            {k: reference.probabilities.get(k, 0) for k in candidate.probabilities})


@pytest.mark.parametrize("name", ["qiskit", "cirq", "quest"])
def test_actual_backend_cache_cross_instance(name):
    # Supported backend identities include versions/native binary signature.
    one = actual_backend(name)
    first = dbg.build_debug_trace(program(), one)
    second = dbg.build_debug_trace(program(), actual_backend(name))
    assert second.execution_mode == "cache" and second.cache_hits == 2
    assert second.snapshot(1).statevector == first.snapshot(1).statevector


def test_actual_aer_collapsed_shots_and_final_classical_mapping():
    backend = actual_backend("qiskit")
    trace = dbg.build_measurement_trajectories(bell(), backend, shots=16, seed=19)
    assert trace.shots == 16
    assert {shot.classical_bits for shot in trace.trajectories} == {"00", "11"}
    for shot in trace.trajectories:
        before_reset, reset, final = shot.snapshots[-3:]
        value = shot.classical_bits[0]
        assert before_reset.probabilities[shot.classical_bits] == pytest.approx(1)
        assert reset.probabilities[value + "0"] == pytest.approx(1)
        assert final.probabilities[value + "0"] == pytest.approx(1)
        assert len(shot.snapshots) == 6
        assert shot.metadata["classical_mode"] == "final"
    selected = dbg.build_provider_shot(bell(), backend, seed=19, shot=5)
    assert selected.effective_seed == 23
    assert selected.classical_bits == trace.trajectories[4].classical_bits
    assert selected.snapshots == trace.trajectories[4].snapshots


def test_noisy_and_overbudget_traces_reject_before_execution():
    class FailBackend(FakeBackend):
        def run_trajectory(self, *args, **kwargs):
            pytest.fail("unsupported trajectory executed")
    noisy = Circuit("noise", 1, (Operation("n", "BIT_FLIP", (0,), params=(0.5,)),
                                Operation("m", "MEASURE", (0,), classical_bits=(0,))), num_clbits=1)
    with pytest.raises(dbg.QuantumDebugError, match="noise"):
        dbg.build_measurement_trajectories(noisy, FailBackend(), shots=1)
    with pytest.raises(dbg.QuantumDebugError, match="does not implement"):
        dbg.build_measurement_trajectories(bell(), FakeBackend(), shots=1)
    with pytest.raises(dbg.QuantumDebugError, match="budget"):
        dbg.build_measurement_trajectories(bell(), FailBackend(), shots=129)
    with pytest.raises(dbg.QuantumDebugError, match="seed"):
        dbg.build_provider_shot(bell(), FailBackend(), seed=(1 << 31)-1, shot=2)
    with pytest.raises(dbg.QuantumDebugError, match="budget"):
        dbg.build_debug_trace(Circuit("wide", 20), FakeBackend())
    actual = actual_backend("qiskit")
    with pytest.raises(BackendUnavailable, match="budget"):
        actual.run_incremental(Circuit("wide", 20))
    with pytest.raises(BackendUnavailable, match="noise"):
        actual.run_trajectory(noisy)


def test_actual_provider_capture_cancellable_editor_and_ideal_separation(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PyQt6")
    actual_backend("qiskit")
    from PyQt6 import QtWidgets
    from quantum.ui.circuit_editor import build_editor
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    widget = build_editor(QtWidgets)
    def wait_for_end():
        deadline = time.monotonic() + 20
        while widget.has_running_jobs() and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.01)
        assert not widget.has_running_jobs(), widget.status_label.text()
    try:
        widget.canvas.set_circuit(bell())
        widget.backend_combo.setCurrentIndex(widget.backend_combo.findData("cirq"))
        assert not widget.provider_button.isEnabled()
        widget.backend_combo.setCurrentIndex(widget.backend_combo.findData("qiskit"))
        assert widget.provider_button.isEnabled()
        widget.provider_button.click()
        assert widget.has_running_jobs()
        widget.cancel_button.click()
        wait_for_end()
        assert widget.debug_trace is None and "Cancelled" in widget.status_label.text()
        widget.replay_seed_input.setValue(19)
        widget.replay_shot_input.setValue(5)
        widget.provider_button.click()
        wait_for_end()
        assert "Actual Aer shot capture ready" in widget.status_label.text(), widget.status_label.text()
        assert isinstance(widget.debug_trace, dbg.ProviderShotTrace)
        assert widget.debug_trace.effective_seed == 23
        widget.debug_slider.setValue(widget.debug_trace.num_steps)
        assert "final register, not per-boundary history" in widget.debug_summary.text()
        widget.replay_button.click()
        wait_for_end()
        assert "Ideal shot replay ready" in widget.status_label.text()
        assert not isinstance(widget.debug_trace, dbg.ProviderShotTrace)
    finally:
        for worker in widget._workers[:]:
            worker.cancel()
            worker.wait()
        app.processEvents()
        widget.close()
        app.processEvents()
