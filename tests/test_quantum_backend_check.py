"""Regression tests for the headless standalone launcher diagnostics."""
import contextlib
import io
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import quantum_app
from quantum.service import backend_check


def discovery(*installed):
    return {name: {"installed": name in installed} for name in backend_check.BACKENDS}


class BackendCheckTest(unittest.TestCase):
    def invoke(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = quantum_app.main(["--check-backends", *args])
        return status, json.loads(out.getvalue())

    def test_discovery_is_not_a_successful_backend_smoke(self):
        from quantum.backends import registry
        with patch.object(registry, "_installed", return_value=True):
            rows = registry.available_backends()
        self.assertEqual({row["status"] for row in rows.values()}, {"detected_unverified"})
        self.assertTrue(all(row["installed"] for row in rows.values()))

    def test_missing_optional_and_required(self):
        with patch.object(backend_check, "available_backends", return_value=discovery()):
            code, data = self.invoke()
            self.assertEqual(code, 0)
            self.assertEqual({row["status"] for row in data["backends"].values()}, {"missing"})
            self.assertEqual(self.invoke("--require-backend", "cirq")[0], 1)

    def test_detected_but_unusable_backend(self):
        with patch.object(backend_check, "available_backends", return_value=discovery("cirq")), \
             patch.object(backend_check, "create_backend", side_effect=ImportError("broken dependency")):
            code, data = self.invoke()
            self.assertEqual(code, 1)
            self.assertEqual(data["backends"]["cirq"]["status"], "failed")
            self.assertIn("broken dependency", data["backends"]["cirq"]["detail"])

    def test_actual_bell_validation_distinguishes_wrong_state(self):
        backend = SimpleNamespace(run=lambda *args, **kwargs: SimpleNamespace(
            status="COMPLETED", counts={}, statevector=[(1,0),(0,0),(0,0),(0,0)],
            probabilities={"00": 1.0}))
        with patch.object(backend_check, "available_backends", return_value=discovery("qiskit")), \
             patch.object(backend_check, "create_backend", return_value=backend):
            code, data = self.invoke()
            self.assertEqual(code, 1)
            self.assertEqual(data["backends"]["qiskit"]["status"], "failed")
            self.assertIn("Bell", data["backends"]["qiskit"]["detail"])

    def test_correct_bell_passes_and_can_be_required(self):
        r = 2 ** -0.5
        backend = SimpleNamespace(run=lambda *args, **kwargs: SimpleNamespace(
            status="COMPLETED", counts={}, statevector=[(r,0),(0,0),(0,0),(r,0)],
            probabilities={"00": 0.5, "11": 0.5}))
        with patch.object(backend_check, "available_backends", return_value=discovery("qiskit")), \
             patch.object(backend_check, "create_backend", return_value=backend):
            code, data = self.invoke("--require-backend", "qiskit")
            self.assertEqual(code, 0)
            self.assertEqual(data["backends"]["qiskit"]["status"], "passed")
            self.assertAlmostEqual(data["backends"]["qiskit"]["fidelity"], 1.0)


if __name__ == "__main__":
    unittest.main()
