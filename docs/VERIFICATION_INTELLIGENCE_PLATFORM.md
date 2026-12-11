# WENGOLD Verification Intelligence Platform

## Purpose

Deliver the five-stage verification-intelligence programme on top of WENGOLD's existing graph, validity kernel and append-only evidence ledger. This document is the implementation contract and staged acceptance plan. It does not claim that the capabilities below are already implemented.

## Existing foundations to reuse

- **Dependency graph:** source, design, verification and result dependencies.
- **Validity kernel:** conservative `VALID` / `INVALIDATED` / `UNKNOWN` classification.
- **Evidence ledger:** content-addressed, append-only records bound to source and run fingerprints.
- **Tool adapters and front-ends:** retain explicit tool outcomes and unresolved constructs.
- **Six independent DV quality gates:** keep readiness separate from correctness and external rater scores.

Do not create a second evidence ledger, dependency graph or incremental invalidation engine. Extend the existing abstractions through narrow adapters.

## Non-negotiable evidence rules

1. Generated content is `DRAFT` until reviewed and executed by the appropriate tool.
2. A file existing on disk is not proof that a compile, simulation, assertion or coverage run occurred.
3. Preserve raw tool output, exit status, tool/version, command, seed, environment fingerprint, source hashes and timestamps.
4. Keep execution outcome, evidence freshness, claim strength and engineering acceptance as separate dimensions.
5. Missing dependencies or unsupported semantics produce `UNKNOWN`, never an optimistic pass.
6. Simulation observations, bounded checks and formal proofs are different claim strengths.
7. Failed, timed-out, crashed and inconclusive evidence must remain visible.
8. AI output may propose a hypothesis or test; only independent evidence may close it.
9. Every result must be reproducible or explicitly marked non-reproducible with the reason.
10. No invented weighted score. The six external raters retain ownership of their scores.

## Target architecture

```text
Specification + RTL + constraints + verification sources
                         |
                  Intake / hashing
                         |
             Existing WENGOLD dependency graph
                         |
          Evidence Integrity and provenance layer
                         |
       +-----------------+-----------------+
       |                 |                 |
  Six gate adapters  Mutation engine  Transaction telemetry
       |                 |                 |
       +-----------------+-----------------+
                         |
          Existing validity kernel + ledger
                         |
       Incremental re-verification scheduler
                         |
        Simulator / formal / coverage adapters
                         |
        Evidence report + human acceptance review
```

All new components must consume and emit stable graph/ledger identities. They must not bypass the validity kernel when deciding whether old evidence is reusable.

# Stage 1 — Evidence Integrity

## Deliverables

- A versioned evidence envelope for every artifact and run.
- SHA-256 identities for source inputs, generated artifacts, raw logs and normalized reports.
- Provenance fields: producer, tool, tool version, command, seed, environment fingerprint, start/end time, exit status and source revision.
- Explicit evidence kinds: review, compile, simulation, assertion, formal, coverage, mutation and manual attestation.
- Evidence state transitions that preserve raw outcomes and never rewrite a failure as a pass.
- Traceability links from requirement → RTL symbol/range → verification artifact → run → result.
- A verifier that recomputes hashes and checks that referenced files and ranges still match.
- Append evidence to the existing WENGOLD ledger; do not introduce a competing ledger.

## Required distinctions

- `DRAFT`: generated but not reviewed.
- `REVIEWED`: human review recorded; not necessarily compiled or run.
- `EXECUTED`: tool execution is evidenced.
- `ACCEPTED`: an authorized reviewer accepts the claim within its declared scope.
- `STALE`, `INVALIDATED`, `UNKNOWN`: freshness/validity classifications remain kernel decisions, not execution outcomes.

A run may be `EXECUTED` and still have outcome `failed`, `timed_out` or `inconclusive`.

## Acceptance criteria

- Tampering with a source, artifact or log is detected by hash verification.
- Missing logs, fabricated paths, invalid line ranges, duplicate IDs and malformed envelopes are rejected.
- A tool-missing or timed-out run cannot be represented as a pass.
- Evidence is traceable to exact source and environment fingerprints.
- Existing ledger chain/checkpoint validation remains intact.
- Unit tests cover tampering, truncation, path traversal, duplicate IDs and stale evidence.

# Stage 2 — Six-Gate Intelligence

Keep the six gates independent:

1. `rate-testplan`
2. `rate-monitors-and-drivers`
3. `rate-scoreboard-and-predictor`
4. `rate-sva`
5. `rate-fcov`
6. `rate-testcases`

## Gate-specific checks

### Test plan
- Parse requirements into atomic, stable IDs.
- Identify ambiguous, conflicting and unmapped requirements.
- Trace every requirement to scenarios, tests, assertions and coverage targets.
- Identify boundary, reset, error, concurrency and backpressure gaps.

### Monitors and drivers
- Check interface/clock/reset declarations and clocking-block use.
- Check passive monitor behavior and handshake-based transaction capture.
- Review VALID/READY stability, reset behavior, backpressure and response handling.
- Compile generated components with the selected simulator and UVM library before claiming compile evidence.

### Scoreboard and predictor
- Require a predictor independent of DUT implementation logic.
- Check transaction matching keys, ordering policy, byte enables, errors and reset flushing.
- Check accepted/completed/outstanding accounting with explicit reset-abort semantics.
- Require self-checking simulation evidence.

### SVA
- Check clocking, reset disable conditions, assumptions and bind targets.
- Record assertion attempts, successes, failures and vacuity status when the tool exposes them.
- Require both assertion execution evidence and a non-vacuity review.
- A parsed assertion file alone is not a successful assertion run.

### Functional coverage
- Review coverpoints, crosses, sampling events, legal bins and justified exclusions.
- Distinguish structural coverage model review from measured coverage.
- Preserve raw coverage database/report identity and tool/version.
- Do not infer cross coverage or complete closure from a hit-only normalized list.

### Testcases
- Trace each testcase to plan rows and expected checks.
- Require deterministic seed policy, timeout/deadlock handling and self-checking criteria.
- Preserve expected-negative outcomes separately from infrastructure failures.
- Detect duplicate or redundant tests only with explainable evidence.

## Acceptance criteria

- Each gate has its own validator and independent status.
- Gate readiness never means technical correctness.
- The report lists exact missing evidence and unresolved requirements.
- A failure in one gate does not silently change another gate's status.
- The six-gate report is linked to the same evidence envelope and ledger records.

# Stage 3 — Verification Effectiveness

## Mutation engine

Start with bounded, reviewable mutations, not unrestricted source rewriting.

Mutation families:
- Address decode boundary and target selection.
- Response code and response-ID corruption.
- Dropped or stuck VALID.
- Payload instability while stalled.
- Byte-strobe corruption.
- Arbitration priority/selection faults.
- Missing, duplicated or reordered response.
- Reset-state and outstanding-transaction handling.

Each mutant record must include original source hash, mutated source hash, mutation operator, exact source range, build/run identity and disposition.

Classify outcomes:
- `KILLED`: a relevant checker detects the mutant.
- `SURVIVED`: the test completed without detection.
- `NOT_ACTIVATED`: the mutated behavior was not reached.
- `NOT_OBSERVED`: behavior was reached but no checker could observe the difference.
- `INVALID`: mutant did not compile or is otherwise unusable.
- `EQUIVALENT`: demonstrated equivalent for the declared scope; requires review.

Report mutation score only with the denominator and exclusions visible:
`killed / (valid non-equivalent mutants)`.
Never hide invalid, unactivated or unobserved mutants in a single percentage.

## Additional effectiveness checks

- Assertion mutation: remove/negate selected properties and confirm tests or formal checks expose the change.
- Scoreboard mutation: inject predictor/matcher defects and verify self-checking tests detect them.
- Coverage closure: map uncovered bins to proposed stimulus, run tests, then compare real reports.
- Regression quality: track deterministic reproducibility, failure classification and test redundancy.

## Acceptance criteria

- Every mutation is reproducible from immutable source identities.
- Mutant outcomes are supported by actual tool evidence.
- Equivalent mutants require a documented review decision.
- Mutation results do not alter the original RTL or baseline evidence.
- A surviving mutant produces a specific verification-gap item, not an automatic RTL defect claim.

# Stage 4 — Advanced Debug

## Transaction-aware evidence model

Define a stable transaction identity with fields appropriate to the protocol and testbench, for example:
- run ID and test/sequence ID;
- source agent/port;
- transaction ID and parent/child relation;
- address, opcode and burst context where applicable;
- accept, issue, response and completion event references.

Instrument sequence, driver, monitor, scoreboard, assertions and DUT observation points where feasible. Correlation must use explicit IDs and protocol events. Timestamp proximity alone is not causality.

## Debug capabilities

- Align transaction lifecycle events across UVM, RTL traces, assertions and scoreboards.
- Preserve unknown values and timestamp precision from source waveforms.
- Group repeated failures by normalized signature while retaining raw logs.
- Generate ranked root-cause hypotheses with supporting and contradicting evidence.
- Identify the smallest confirmation test for each hypothesis.
- Cross-probe a failure to graph nodes and calculate downstream evidence invalidation.
- Keep AI-generated hypotheses unverified until a test, proof or human review supports them.

## Acceptance criteria

- Every displayed correlation links to source evidence and a run identity.
- Missing instrumentation is shown as an explicit gap.
- The debugger never labels temporal coincidence as causal proof.
- Failure clusters can be traced back to individual raw failures.
- Hypotheses include confidence rationale and a falsification test.

# Stage 5 — Research Platform

## Incremental re-verification

Use the existing dependency graph and validity kernel to compute the minimum new evidence after changes to:
- RTL and packages;
- specifications and register maps;
- constraints and clock/reset definitions;
- testbench components, sequences and scoreboards;
- assertions, coverage models and tool configuration.

The scheduler must propagate invalidation through derived results. Reuse only evidence the kernel can prove unaffected; otherwise return `UNKNOWN` and schedule the needed run.

## Cross-validation

- Compare simulation observations with bounded/formal checks where the models overlap.
- Record model boundaries and unsupported constructs.
- Treat disagreement as a diagnostic finding; do not select the more favorable result.
- Keep proof assumptions, bounds and abstraction limits attached to every formal claim.

## Reusable IP knowledge

- Version protocol check patterns and requirement templates.
- Store failure signatures and confirmed fixes with provenance.
- Reuse only templates whose protocol/configuration scope matches.
- Keep project-specific evidence isolated unless explicitly exported and reviewed.

## Research metrics

Track, without conflating them:
- evidence integrity failures;
- stale/unknown evidence rate;
- incremental rerun reduction versus full regression;
- mutant detection and activation/observation rates;
- assertion vacuity rate;
- requirement traceability completeness;
- reproducibility rate;
- time to isolate and confirm root cause.

## Acceptance criteria

- A controlled change invalidates only proven-dependent results; uncertain dependencies become `UNKNOWN`.
- Derived evidence is invalidated transitively.
- Formal/simulation disagreement is preserved and reported.
- Reuse decisions are independently verifiable from ledger and graph state.
- Performance claims are backed by reproducible baseline comparisons.

# Delivery sequence and release gates

| Release | Scope | Exit condition |
|---|---|---|
| R1 | Stage 1 evidence envelope, integrity verifier and ledger integration | Tamper and provenance tests pass |
| R2 | Stage 2 six gate adapters and report integration | Each gate independently validates real evidence |
| R3 | Stage 3 mutation framework and first protocol mutation pack | Mutants execute and outcomes are reproducible |
| R4 | Stage 4 transaction event schema, correlation and failure clustering | Correlations cite explicit transaction/event identities |
| R5 | Stage 5 incremental scheduler integration and cross-validation | Controlled change tests prove correct invalidation/reuse |

Each release requires code review, unit tests, integration tests and a documented tool-backed demonstration. Do not merge a release based only on generated documentation or AI review.

## Initial implementation order

1. Inspect and map existing graph, kernel, ledger, tool-run and six-gate APIs.
2. Define the evidence envelope and migration/compatibility tests.
3. Add evidence integrity verification and ledger integration.
4. Adapt each of the six gates to the common evidence envelope.
5. Add mutation execution and result classification.
6. Add explicit transaction event instrumentation and correlation.
7. Connect the scheduler to existing validity decisions and prove invalidation behavior.
8. Publish a reproducible demonstration and limitations report.

## Explicit non-goals

- No claim that AI can certify a chip.
- No single opaque confidence score replacing independent evidence.
- No automatic acceptance of generated RTL, UVM, SVA or coverage models.
- No causal claim from waveform timing alone.
- No reuse of evidence when dependencies are missing or unresolved.
- No patent novelty claim without a separate prior-art search and legal review.
