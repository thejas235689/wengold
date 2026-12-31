#!/usr/bin/env bash
# Reproduce the shipped counter4 smoke against official Accellera UVM 2020.3.1.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  echo "usage: bash tools/verify-verilator-uvm.sh UVM_RELEASE_OR_SRC EVIDENCE_DIR" >&2
  exit 2
fi
uvm="$(cd -- "$1" && pwd)"
if [ -f "$uvm/src/uvm_pkg.sv" ]; then
  uvm="$uvm/src"
fi
if [ ! -f "$uvm/uvm_pkg.sv" ] || [ ! -f "$uvm/uvm_macros.svh" ]; then
  echo "Expected the official UVM release root or its src directory" >&2
  exit 2
fi
if ! command -v "${VERILATOR:-verilator}" >/dev/null; then
  echo "Verilator 5.048 was used for this regression; add it to PATH or set VERILATOR" >&2
  exit 2
fi
root="$(cd -- "$(dirname -- "$0")/.." && pwd)"
mkdir -p -- "$2"
output="$(cd -- "$2" && pwd)"
verilator="${VERILATOR:-verilator}"
build="$output/obj"
"$verilator" --version | tee "$output/verilator-version.txt"
cd "$root/examples/dv_workflow"
# Group generated C++ and disable optimization: this is a behavior smoke,
# not a performance benchmark, and the full UVM library is expensive to build.
args=(--binary --timing -j "${VERILATOR_JOBS:-2}" --output-groups 24
      -MAKEFLAGS 'OPT_FAST=-O0 OPT_SLOW=-O0 OPT_GLOBAL=-O0'
      -Wno-fatal -DUVM_NO_DPI
      "+incdir+$uvm" --top-module counter4_uvm_tb --Mdir "$build"
      "$uvm/uvm_pkg.sv" rtl/counter4.sv tb/counter4_uvm_tb.sv)
printf '%q ' "$verilator" "${args[@]}" > "$output/compile-command.txt"
printf '\n' >> "$output/compile-command.txt"
if ! "$verilator" "${args[@]}" >"$output/compile.log" 2>&1; then
  tail -100 "$output/compile.log" >&2
  exit 1
fi

run_case() {
  local name="$1"
  shift
  if ! timeout 60 "$build/Vcounter4_uvm_tb" +verilator+seed+1 +UVM_TESTNAME=counter4_test "$@" >"$output/$name.log" 2>&1; then
    cat "$output/$name.log" >&2
    echo "$name: simulation did not complete normally" >&2
    return 1
  fi
  cat "$output/$name.log"
  grep -Eq '^[[:space:]]*UVM_FATAL[[:space:]]*:[[:space:]]*0[[:space:]]*$' "$output/$name.log"
}
run_case positive
grep -Fx 'COUNTER4_UVM_PASS' "$output/positive.log"
grep -Eq '^[[:space:]]*UVM_ERROR[[:space:]]*:[[:space:]]*0[[:space:]]*$' "$output/positive.log"

run_case known-bad +COUNTER4_INJECT_FAILURE
grep -Eq 'UVM_ERROR.*\[COUNT\].*intentional mismatch' "$output/known-bad.log"
grep -Eq '^[[:space:]]*UVM_ERROR[[:space:]]*:[[:space:]]*1[[:space:]]*$' "$output/known-bad.log"
if grep -Fxq 'COUNTER4_UVM_PASS' "$output/known-bad.log"; then
  echo "known-bad simulation claimed PASS" >&2
  exit 1
fi
echo 'PASS: real counter4 UVM execution succeeded and its checker caught the deliberate mismatch.'
