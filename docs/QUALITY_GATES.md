# Six Independent DV Quality Gates

WENGOLD uses six independent quality gates corresponding to the external raters:

1. `rate-testplan`
2. `rate-monitors-and-drivers`
3. `rate-scoreboard-and-predictor`
4. `rate-sva`
5. `rate-fcov`
6. `rate-testcases`

The gates share one evidence contract, but they do not share scores. A gate's
readiness is not a quality score and is not a claim that the design is verified.
The external rater remains the sole owner of its 0-100 criterion score and
file:line-based judgment. WENGOLD must not invent weights or calculate an
overall weighted score without the raters' actual weights and scores.

## Artifact evidence contract

Every generated artifact must carry:

- `requirement_ids`: one or more stable specification requirement IDs.
- `rtl_refs`: RTL file, 1-based line range, and exact signal names.
- `implementation`: generated artifact file and 1-based line range.
- `evidence`: paths to actual review, compile, simulation, assertion or coverage evidence.
- `limitations`: explicit unresolved requirements, assumptions and unsupported behavior.

Evidence records have `kind`, `path`, and `result`. Allowed results are
`observed`, `passed`, `failed`, and `inconclusive`. A failed or inconclusive
run remains visible; it is never converted into a pass.

## Gate-specific evidence

| Gate | Required artifact types | Minimum evidence kinds |
|---|---|---|
| `rate-testplan` | `test_plan` | `traceability_matrix` |
| `rate-monitors-and-drivers` | `driver`, `monitor`, `agent` | `driver_compile`, `protocol_monitor` |
| `rate-scoreboard-and-predictor` | `scoreboard`, `predictor` | `scoreboard_simulation`, `transaction_accounting` |
| `rate-sva` | `assertions` | `assertion_run`, `nonvacuity` |
| `rate-fcov` | `functional_coverage` | `covergroup_review`, `coverage_run` |
| `rate-testcases` | `testcase`, `test_suite` | `testcase_run`, `plan_trace` |

The minimum evidence kinds are presence checks, not proof of evidence quality.
The rater still judges protocol correctness, completeness, corner-case depth,
vacuity, bin quality, meaningful stimulus and requirement coverage.

## State model

- `NOT_EVALUATED`: no artifact was submitted for the gate.
- `BLOCKED`: artifact metadata, source references or required evidence is missing or invalid.
- `READY_FOR_RATING`: the evidence contract is structurally complete and can be handed to the rater.

A gate can be `READY_FOR_RATING` even when its evidence says `failed` or
`inconclusive`; readiness means the rater has inspectable evidence, not that
the evidence passed. Human review and the external score determine quality.

The evaluator checks project-relative paths, path traversal, file existence,
1-based line ranges, signal references, requirement IDs and required evidence
kinds. It does not parse SystemVerilog semantics or verify that a signal name
really exists in the cited RTL. That remains a parser/rater responsibility.

## Suggested workflow

1. Intake and hash the specification, register map, RTL and build configuration.
2. Extract requirement IDs and RTL module/signal/line references.
3. Generate the six artifact families independently.
4. Attach the same evidence contract to every artifact.
5. Compile drivers/monitors and execute protocol checks.
6. Run scoreboard and transaction-accounting tests.
7. Run assertions with reset and non-vacuity evidence.
8. Review functional coverage model structure and execute it against real tests.
9. Execute every testcase and map results back to plan rows.
10. Run `evaluate_quality_gates`; repair blocked gates without hiding failures.
11. Submit each gate's artifact bundle separately to its rater.
12. Record each rater's score, rationale and cited file:line evidence. Only then
    calculate the externally weighted mean using the actual published weights.

## Python API

```python
from wengold.quality_gates import evaluate_quality_gates

report = evaluate_quality_gates(manifest, project_root="./project")
```

The report preserves each validated evidence record (including failed and
inconclusive results), rejects malformed gate entries and duplicate artifact ids,
and deliberately sets every score and the weighted overall score to `None`.
It reports structural readiness only.
