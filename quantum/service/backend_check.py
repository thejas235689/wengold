"""Headless diagnostic of optional, local Quantum Studio simulator engines."""
from __future__ import annotations

import json
from math import sqrt

from quantum.backends import available_backends, create_backend
from quantum.core.circuit_ir import Circuit, Operation

BACKENDS = ("qiskit", "cirq", "quest")


def check_backends(required=()):
    """Separate discovered packages from verified execution of a tiny Bell circuit."""
    discovery = available_backends()
    circuit = Circuit("backend-smoke", 2, (
        Operation("h", "H", (0,)), Operation("cx", "CX", (1,), (0,)),
    ))
    expected = (1 / sqrt(2), 0j, 0j, 1 / sqrt(2))
    rows = {}
    for name in BACKENDS:
        info = discovery[name]
        if not info["installed"]:
            rows[name] = {"status": "missing", "detail": info.get("note") or
                          ", ".join(info.get("missing_dependencies", [name]))}
            continue
        try:
            from quantum.verification.differential import compare_statevector_result

            result = create_backend(name).run(circuit, shots=16, seed=7)
            comparison = compare_statevector_result(result, expected, atol=1e-7)
            if not comparison.matches:
                raise ValueError("Bell statevector or probabilities differ from the ideal result")
            rows[name] = {"status": "passed", "fidelity": comparison.fidelity}
        except Exception as exc:
            rows[name] = {"status": "failed", "detail": f"{type(exc).__name__}: {exc}"}
    failed = [name for name, row in rows.items() if row["status"] == "failed"]
    missing_required = [name for name in required if rows[name]["status"] != "passed"]
    return {"evidence": "local Bell statevector smoke only", "backends": rows}, bool(failed or missing_required)


def print_check(required=()):
    report, failed = check_backends(required)
    print(json.dumps(report, indent=2))
    return int(failed)
