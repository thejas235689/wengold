# Xezim coverage + waveform evidence bridge

WENGOLD imports Xezim `xezim_cov.json` and VCD output as first-class debug evidence.
Imported measurements remain separate from Local AI hypotheses.

## Coverage

Xezim records observed functional bin hits, assertion pass/fail counters, and
optional statement/branch/toggle code coverage. Its functional coverage JSON
does not enumerate all unhit bins or provide a functional coverage percentage.
WENGOLD therefore does not infer 100% from a sparse database. Supply a separately
reviewed bin model before calculating closure. Exclusions require explicit waivers.

## Waveforms

The initial bridge parses VCD declarations, simulation timestamps, scalar/vector
values, and preserves X/Z. FST and XTrace decoding are future adapter work; do not
rename or treat them as VCD.

## Root-cause workflow

1. Select a failed assertion, test, or uncovered bin.
2. Display assertion counters and measured coverage hits.
3. Filter VCD changes by signal and time window.
4. Send bounded evidence to Local AI for RTL/driver/monitor/scoreboard hypotheses.
5. Re-run a confirming test before changing root-cause status.

Temporal proximity is not causality. Store run ID, seed, simulator version, top,
source hashes, command, exit status, and artifact hashes with each imported run.

## Python API

```python
from wengold.debug.xezim_evidence import import_coverage, parse_vcd
coverage = import_coverage("results/xezim_cov.json")
waveform = parse_vcd("results/run.vcd")
```

## Current limitations

- VCD only; no FST or XTrace binary decoder yet.
- Functional bin universe extraction is not automatic.
- No UCIS import/merge is claimed.
- Multi-run merge requires matching design and coverage-model identities.

Coverage values are aggregate counts; `sim_time` is a run-end marker, not a
bin-hit timestamp. Waveform run-end context is separate and assumes no time-unit
or clock correspondence until reviewed.
