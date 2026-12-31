# Package-aware combinational and bounded sequential formal checks

WENGOLD's existing in-process RTL frontend remains a small documented
SystemVerilog subset. Its CLI refuses package imports and qualified names
instead of silently treating unresolved package members as local symbols.
The opt-in external engines use **actual Yosys with slang** (`read_slang`
built in or the older separately loaded `slang` plugin, such as included in
OSS CAD Suite).

## Combinational

```sh
yosys -p 'help read_slang' # older installs: yosys -m slang -p 'help read_slang'
wengold formal rtl/alu.sv --engine yosys-slang \
  --source rtl/alu_pkg.sv --property "q == (a ^ 4'h5)"
```

Provide explicit package files in dependency order through repeatable
`--source` flags. The design file contains exactly one named top module.
Slang elaborates the actual package types, constants and expressions. An
observation wire records the Boolean predicate (not just the lowest bit).
The flow synthesizes and flattens the design, checks connectivity, validates
the serialized netlist, then asks Yosys SAT to check the state predicate over
all defined input bits. The input files are never modified and no automatic
repair is attempted. `proof` means exhaustive combinational SAT for the
retained synthesized model and explicit property—not formal equivalence of
the original SystemVerilog to that model.

## Bounded synchronous sequential

```sh
wengold formal rtl/counter.sv --engine yosys-slang-bmc \
  --source rtl/counter_pkg.sv --clock clk --reset rst_n --reset-active low \
  --depth 6 --property "q <= 4'h3"
```

Specify distinct scalar input clock/reset names, explicit reset polarity, and
depth 2–64. All retained sequential cells must use the **same direct positive
edge clock**. Generated clocks, negative edges, multiple clocks, latches,
asynchronous resets, memory state, explicit state initialization, and clock
as data are rejected. This engine uses the actual synthesized model and
Yosys SAT unrolling:

- Frame 1 has reset asserted and arbitrary defined initial state.
- Each transition is one positive-edge clock step, with reset deasserted in
  frames 2 through depth.
- The state predicate is checked in frames 2 through depth (depth−1 sampled
  post-reset states). Other input bits are arbitrary defined each frame.
- Output `bounded` means no counterexample **within that finite bound and
  reset schedule**. It does not establish induction, unbounded safety, reset
  correctness in general, or temporal SVA. An actual counterexample is
  printed as a finite trace excerpt. SAT frames represent abstract clock edges; the displayed
  clock input column is not a literal toggling simulation waveform.

A wrong reset assumption or missing reset implementation can yield a real
bounded counterexample; clock and reset names alone do not imply that the
RTL implements a particular reset behavior.

## Exit and limitations

- Exit **0**: every requested property passed the selected engine's
  combinational proof or finite bounded check (distinguished by output).
- Exit **1**: at least one real counterexample.
- Exit **2**: missing tools, rejected source/model, timeout or ambiguous
  external solver output; no proof claim.

The check supports a Boolean expression or a simple
`assert property (expression);` wrapper. Temporal SVA, system calls, macros,
includes, embedded formal properties, bind, escaped identifiers and initial
blocks are refused. Additional files are package sources only; this is not
a general hierarchical design or filelist frontend. Limit: 16 sources /
2 MiB total, 16 properties, 16 MiB serialized netlist and a per-expression
timeout 1–120 seconds (default 30) shared across elaboration and SAT. Any
X/Z or undriven bits in the resulting model, unsupported SAT cells and
inconsistent clock wiring are refused rather than guessed. The native
external flow assumes two-state defined inputs, not general four-state
simulation equivalence; it does not certify a private RV64 design.

## Real regression and evidence

The dedicated **Package-aware Formal SAT** workflow pins the actual OSS CAD
Suite archive (2026-12-31) and verifies its SHA-256. Run locally with:

```sh
python -m pip install -e '.[dev,formal]'
WENGOLD_REQUIRE_YOSYS_SLANG=1 python -m pytest -q \
  tests/test_formal_package_input.py tests/test_formal_package_sat.py
```

Regression controls include package-qualified typed constants, an actual
wrong combinational package constant, unknown package/symbol, undriven bits,
positive bounded counter, delayed package limit mutation, active-high
reset and bad reset value, initially unconstrained missing reset, and illegal
clock/state configurations. The counter test uses an independent exhaustive
software oracle over all initial 4-bit counter states and enable sequences:
a limit-4 mutation has no out-of-range state in the shallower checked bound,
but the deeper bound reaches q=4 and must fail. This specifically guards
against claiming a bounded pass as an unbounded proof. The actual SAT trace's
reset/enable inputs are also replayed using pinned native Icarus Verilog, with
identical mutated states and healthy states staying in range. No user's private
RTL or local computer is involved.
