"""Optional Matplotlib-backed Bloch sphere, Q-sphere and measurement inspector."""
from __future__ import annotations

from heapq import nlargest


def build_state_visualizer(QtWidgets):
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
    from matplotlib.figure import Figure

    from quantum.visualization.state import bloch_vectors, qsphere_points

    class StateVisualizer(QtWidgets.QWidget):
        def __init__(self, parent=None):
            super().__init__(parent)
            self._bloch = Figure(figsize=(5, 4), tight_layout=True)
            self._qsphere = Figure(figsize=(5, 4), tight_layout=True)
            self._measurements = Figure(figsize=(5, 4), tight_layout=True)
            self._density = Figure(figsize=(5, 4), tight_layout=True)
            self._density_canvas = FigureCanvasQTAgg(self._density)
            self._bloch_canvas = FigureCanvasQTAgg(self._bloch)
            self._qsphere_canvas = FigureCanvasQTAgg(self._qsphere)
            self._measurement_canvas = FigureCanvasQTAgg(self._measurements)
            self._summary = QtWidgets.QLabel("Run a circuit to inspect its quantum state.")
            self._summary.setWordWrap(True)
            tabs = QtWidgets.QTabWidget()
            tabs.addTab(self._bloch_canvas, "Bloch spheres")
            tabs.addTab(self._qsphere_canvas, "Q-sphere")
            tabs.addTab(self._measurement_canvas, "Measurements / probabilities")
            self._amplitudes = QtWidgets.QTableWidget(0, 4)
            self._amplitudes.setHorizontalHeaderLabels(["Basis", "Real", "Imaginary", "Probability"])
            self._amplitudes.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
            tabs.addTab(self._amplitudes, "Amplitudes")
            tabs.addTab(self._density_canvas, "Density matrix")
            self.tabs = tabs
            layout = QtWidgets.QVBoxLayout(self)
            layout.addWidget(self._summary)
            layout.addWidget(tabs, 1)
            self.setMinimumWidth(380)
            self._draw_empty()

        def _draw_empty(self):
            ax = self._bloch.add_subplot(111, projection="3d")
            self._draw_sphere(ax)
            ax.set_title("Single-qubit reduced states")
            self._bloch_canvas.draw()
            ax2 = self._qsphere.add_subplot(111, projection="3d")
            self._draw_sphere(ax2)
            ax2.set_title("Basis states on Q-sphere")
            self._qsphere_canvas.draw()
            self._measurements.add_subplot(111).set_title("No measurement counts yet")
            self._clear_density()
            self._measurement_canvas.draw()

        @staticmethod
        def _draw_sphere(ax):
            import numpy as np
            u = np.linspace(0, 2 * np.pi, 40)
            v = np.linspace(0, np.pi, 24)
            x = np.outer(np.cos(u), np.sin(v))
            y = np.outer(np.sin(u), np.sin(v))
            z = np.outer(np.ones_like(u), np.cos(v))
            ax.plot_wireframe(x, y, z, rstride=4, cstride=4, alpha=0.15, linewidth=0.5)
            ax.set(xlim=(-1.1, 1.1), ylim=(-1.1, 1.1), zlim=(-1.1, 1.1))
            ax.set_xlabel("X")
            ax.set_ylabel("Y")
            ax.set_zlabel("Z")
            ax.set_box_aspect((1, 1, 1))

        def _clear_state(self):
            self._amplitudes.setRowCount(0)
            for figure, canvas in ((self._bloch, self._bloch_canvas),
                                   (self._qsphere, self._qsphere_canvas)):
                figure.clear()
                figure.add_subplot(111).set_title("No pure-state vector for this result")
                canvas.draw_idle()

        def _clear_density(self):
            self._density.clear()
            self._density.add_subplot(111).set_title("No density matrix for this result")
            self._density_canvas.draw_idle()

        def set_density_matrix(self, density):
            import numpy as np
            entries = np.asarray(density, dtype=float)
            matrix = entries[:, :, 0] + 1j * entries[:, :, 1]
            self._density.clear()
            mag = self._density.add_subplot(121)
            phase = self._density.add_subplot(122)
            magnitude = np.abs(matrix)
            mag.imshow(magnitude, cmap="viridis", vmin=0, vmax=1)
            phase.imshow(np.ma.masked_where(magnitude < 1e-12, np.angle(matrix)),
                         cmap="twilight", vmin=-np.pi, vmax=np.pi)
            mag.set_title("Magnitude")
            phase.set_title("Phase (radians)")
            for axes in (mag, phase):
                axes.set_xlabel("Column basis index")
                axes.set_ylabel("Row basis index")
            self._density_canvas.draw_idle()
            self.tabs.setCurrentWidget(self._density_canvas)

        def set_statevector(self, statevector):
            self._clear_density()
            self._measurements.clear()
            self._measurements.add_subplot(111).set_title("No measurement counts for this statevector")
            self._measurement_canvas.draw_idle()
            limit = 64
            magnitudes = ((i, float(x), float(y), float(x) ** 2 + float(y) ** 2)
                          for i, (x, y) in enumerate(statevector))
            largest = nlargest(limit, magnitudes, key=lambda row: row[3])
            largest = [row for row in largest if row[3] > 0]
            width = (len(statevector) - 1).bit_length()
            self._amplitudes.setRowCount(len(largest))
            for row, (index, real, imag, probability) in enumerate(largest):
                for col, value in enumerate((format(index, f"0{width}b"),
                                            f"{real:.7g}", f"{imag:.7g}", f"{probability:.7g}")):
                    self._amplitudes.setItem(row, col, QtWidgets.QTableWidgetItem(value))
            self.tabs.setCurrentIndex(0)
            vectors = bloch_vectors(statevector)
            points = qsphere_points(statevector)
            self._bloch.clear()
            ax = self._bloch.add_subplot(111, projection="3d")
            self._draw_sphere(ax)
            for vector in vectors:
                ax.quiver(0, 0, 0, vector.x, vector.y, vector.z, arrow_length_ratio=0.12)
                ax.text(vector.x, vector.y, vector.z, f" q{vector.qubit}")
            ax.set_title("Reduced-state Bloch vectors")
            self._bloch_canvas.draw()

            self._qsphere.clear()
            qax = self._qsphere.add_subplot(111, projection="3d")
            self._draw_sphere(qax)
            if points:
                import math
                xs, ys, zs, sizes, colors = [], [], [], [], []
                for point in points:
                    xs.append(math.sin(point.theta) * math.cos(point.phi))
                    ys.append(math.sin(point.theta) * math.sin(point.phi))
                    zs.append(math.cos(point.theta))
                    sizes.append(40 + 700 * point.probability)
                    colors.append(point.phase)
                qax.scatter(xs, ys, zs, s=sizes, c=colors, cmap="twilight",
                            vmin=-math.pi, vmax=math.pi, depthshade=True)
                for point, x, y, z in zip(points, xs, ys, zs):
                    qax.text(x, y, z, f" {point.basis}")
            qax.set_title("Q-sphere: Hamming-weight latitude / relative phase longitude")
            self._qsphere_canvas.draw()
            self._summary.setText(
                f"{len(vectors)} qubits · {len(points)} displayed basis states · "
                "Q-sphere displays at most 2,048 highest-probability states; phase is relative to the largest amplitude."
            )

        def _set_histogram(self, outcomes, *, exact):
            self._clear_density()
            self._clear_state()
            self._measurements.clear()
            ax = self._measurements.add_subplot(111)
            present = [(key, value) for key, value in outcomes.items() if value > 0]
            largest = nlargest(64, present, key=lambda pair: pair[1])
            keys = [key for key, _ in largest]
            values = [value for _, value in largest]
            ax.bar(keys, values)
            label = "Basis state q[n-1]...q[0]" if exact else "Classical outcome c[n-1]...c[0]"
            ax.set_xlabel(label)
            ax.set_ylabel("Probability" if exact else "Shots")
            ax.set_title("Exact ensemble probabilities" if exact else "Measurement histogram")
            ax.tick_params(axis="x", rotation=45)
            self._measurement_canvas.draw_idle()
            self.tabs.setCurrentIndex(2)
            kind = "Exact ensemble" if exact else f"{sum(outcomes.values())} shots"
            self._summary.setText(
                f"{kind} · {len(present)} nonzero outcomes · "
                f"showing {len(largest)} · no pure statevector inferred."
            )

        def set_measurements(self, counts):
            self._set_histogram(counts, exact=False)

        def set_probabilities(self, probabilities):
            self._set_histogram(probabilities, exact=True)

    return StateVisualizer()
