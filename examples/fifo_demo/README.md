# SystemVerilog editor walkthrough

This FIFO demo includes the RTL, assertions, a self-checking testbench and a Verilator VCD. From the repository root, start the native desktop with Python 3.11 or later and PyQt6. Install pyslang in the same environment for syntax checks.

```sh
sh wengold.sh desktop --native examples/fifo_demo
```

1. In **RTL Editor**, open **rtl/sync_fifo.sv**. Press **F11** for focus mode.
2. Select **count** in the outline to jump to its declaration. Use **Ctrl+F** to find its uses or **Ctrl+G** to jump to a line.
3. Press **F5** to check the saved file. Select a diagnostic with a source location to jump to it. Save changes with **Ctrl+S** before checking again.
4. Select **Waveform** and load **waves/fifo.vcd**. Click a time to inspect the values. At 76 ns the FIFO is full. The next write of FF is rejected.
5. Click a signal name to find the first matching token in the open file. This is a text lookup and can match another scope.

![Native SystemVerilog editor showing the example FIFO](../../docs/assets/wengold-systemverilog.png)

## Regenerate the trace

With a timing-capable Verilator, make and a C++20 compiler installed, run the following from the repository root.

```sh
sh examples/fifo_demo/run.sh
```

The testbench checks 14 cycles including simultaneous requests and the full and empty boundaries. Refresh the VCD after rerunning the simulation. The saved trace can predate edits to the source.

The independent [RH research agent](../../docs/RH_AGENT.md) is available from **Agents → RH research**. Its forecasts do not affect verification results.

Open **Agents → Verification ML** to generate boundary stimulus and draft FIFO
assertions. Follow the [verification ML walkthrough](../../docs/VERIFICATION_ML.md)
to replay them against this RTL with an independent queue scoreboard.
