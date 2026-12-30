# Satya native execution and portable campaign previews

WENGOLD's local Satya adapter supports the upstream bounded portable interpreter
and campaign construction from Satya commit
`90d1ca297b27f26d3fbbc623d1dff8c007b44f70`.
Put a compatible Satya binary on PATH first; the integration workflow builds
this pinned version. Use a project-relative model or a checked `.psf` manifest.

```sh
wengold satya run model.pss --root ./example --action test --seed 7
wengold satya campaign model.pss --root ./example --action test \
  --axis test.value=1,3 --skew-us 0 --tries 4
```

In the native Local AI workbench, select Portable Stimulus / Satya, then
choose **run** or **campaign** in the Satya operation selector. For campaign,
fill the explicit axes separated by semicolons and the skews separated by
commas. The manifest is shown in the artifact preview; status and hashes are
shown in tool evidence.

`run` requests Satya's own portable exec-body interpreter, not DUT simulation
or a shell. The report includes a bounded trace preview and its SHA-256.
An unsupported runtime construct or fatal model message fails the command.

`campaign` requests a generated C/UVM/JSON suite; WENGOLD never compiles or
executes this generated code. The report contains manifest counts, hashes and
bounded text previews of the generated files (up to 150,000 characters per
artifact). Temporary output files are removed. A complete persistent campaign
can be constructed with the upstream Satya CLI in a new output directory.

Repeat `--axis` with explicit integer values only, up to four axes with eight
values each; repeat `--skew-us` for up to eight unique skews in ±1,000 us.
The Cartesian product is capped at 64 cases and solver tries at 8.
WENGOLD checks project-relative files, expands only checked PSS manifest
members, supplies its own temporary output paths, and passes fixed arguments
without a shell. It does not claim to sandbox a malicious installed Satya
executable or guarantee bounded resource usage for arbitrary PSS models.
Commands have a 45-second timeout; artifact previews reject excessive sizes.

Exit 0 means accepted native execution or a nonempty, fully planned suite,
not signoff. Exit 1 indicates a missing tool, rejected execution or malformed
artifact. Exit 2 indicates invalid wrapper arguments or model path. Exit 3
means incomplete evidence or unfilled campaign goals. Hardware execution,
DUT coverage and full PSS conformance remain unverified.
