"""Small bounded amplitude-table helper that works without Matplotlib."""
from quantum.service.debugger import inspect_amplitudes


def build_amplitude_table(QtWidgets):
    table = QtWidgets.QTableWidget(0, 6)
    table.setObjectName("quantumAmplitudeTable")
    table.setHorizontalHeaderLabels(
        ["Basis", "Real", "Imaginary", "Magnitude", "Phase (rad)", "Probability"])
    table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
    return table


def populate_amplitude_table(QtWidgets, table, statevector):
    rows, norm = inspect_amplitudes(statevector, limit=64)
    rows = tuple(row for row in rows if row.probability > 0)
    table.setRowCount(len(rows))
    for index, row in enumerate(rows):
        values = (row.basis_state, f"{row.real:.7g}", f"{row.imag:.7g}",
                  f"{row.magnitude:.7g}", f"{row.phase_radians:.7g}" if row.phase_radians is not None else "—",
                  f"{row.probability:.7g}")
        for col, value in enumerate(values):
            table.setItem(index, col, QtWidgets.QTableWidgetItem(value))
    return norm, len(rows)
