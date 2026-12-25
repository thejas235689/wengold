# Verification ML

Try three small local experiments from **Agents → Verification ML** in WENGOLD.
They use built-in examples even when you have a different project open.
The mathematical names describe the inspiration for each exercise.
No experiment resolves a conjecture, formalizes Fermat’s Last Theorem or grants verification signoff.

```sh
sh wengold.sh desktop --native examples/fifo_demo
```

![The FIFO search panel highlights simultaneous requests at cycles five and nine](assets/verification-ml.png)

The command line uses Python 3.11 or newer and the standard library. The desktop
also needs PyQt6. Models fit locally in memory. They use no external service
and do not write to your project.

| Desktop tab | Command | What you can review |
| --- | --- | --- |
| FIFO search | `sh wengold.sh learn poincare` | A clock-by-clock write and read sequence |
| Overflow | `sh wengold.sh learn beal` | Ranked arithmetic test vectors with exact reference words |
| Draft SVA | `sh wengold.sh learn fermat` | A candidate assertion and a cover for its stimulus |

Use **Copy JSON** or add `--json` to get a structured report. **Copy SystemVerilog**
and `--emit-sv` return a fragment for the [replay bench](../examples/verification_ml/verification_ml.sv.in).
The first two fragments call bench tasks and need matching parameters. A
missed search target or an unsupported sentence disables code export.
The CLI returns exit code 1 for that export request and 2 for invalid input.

## Replay against the demo RTL

From the repository root, use a timing-capable Verilator with make and a C++20 compiler.

```sh
python3 -m examples.verification_ml.replay
python3 -m examples.verification_ml.replay --depth 16 --width 32 --seed 7
```

The runner creates a temporary testbench and enables assertions. It instantiates
the [FIFO](../examples/fifo_demo/rtl/sync_fifo.sv) with eight-bit data and the
chosen depth. A queue scoreboard checks flags and registered read data.
The learned stimulus has to hit both targets in order **before** any directed
checks run. A short directed sequence tests rejected reads and writes, then
drains the queue. The runner retrieves all five SVA templates using known
example phrases. The arithmetic checks run separately in the testbench.
Changing `--width` only changes that arithmetic.

| Replayed configuration | Learned cycles | Total FIFO cycles | SVA templates | Arithmetic vectors |
| --- | ---: | ---: | ---: | ---: |
| Depth 4, width 8, seed 0 | 9 | 21 | 5 | 14 |
| Depth 16, width 32, seed 7 | 33 | 69 | 5 | 14 |

Both configurations passed with Verilator 5.054. In a separate negative check,
a temporary copy of the FIFO accepted writes while full. The scoreboard
detected a flag mismatch at cycle five. These are finite simulation results.
They establish no coverage or speed advantage on other designs.

## FIFO search

```sh
sh wengold.sh learn poincare --depth 8 --episodes 2000 --seed 9
```

The link to Smooth 4D Poincaré is an analogy to searching a graph of allowed
moves. This experiment uses only the FIFO occupancy and which boundary target
has been reached. Tabular Q-learning chooses idle, write, read or both.
The targets are simultaneous requests at full and then at empty. At full the
demo accepts only the read. At empty it accepts only the write.

Depths 2, 4, 8 and 16 are supported. The budget is 1 to 10,000 training
episodes. Evaluation uses the same model. The default run takes 23,700
training transitions and finds a nine-cycle trace, matching the breadth-first
search minimum. Seven of 128 uniform random trials reached both targets within
32 cycles. The random trials exclude training cost. For this small graph,
breadth-first search already gives an exact shortest path.

## Overflow

```sh
sh wengold.sh learn beal --width 16 --seed 0 --json
```

A decision tree scores whether either side of `A^x + B^y = C^z` exceeds
an unsigned word. It uses approximate bit requirements derived from the bases
and exponents. The score is the fraction of training overflows in a leaf.
Exact integer arithmetic supplies the labels and the expected low bits.
Training uses 1,120 synthetic cases at odd widths from 7 to 33. Each test uses
256 different cases at one even width from 8, 12, 16, 24 and 32.

For the eight-bit seed-zero test, the tree got 248 of 256 right, with eight
false alarms and zero missed overflows. A fixed threshold on the largest
estimated term got 237 right. At 16 bits, the tree missed seven overflows.
Keep the exact checks regardless of the score.

The table includes separate directed controls. For instance, `2^8 + 2^3`
is 264, while `2^3` is 8. Both produce the word 8 in eight bits. The
**False equality** row exposes this truncation.

## Draft SVA

```sh
sh wengold.sh learn fermat --requirement "Full and empty are mutually exclusive" --emit-sv
```

The autoformalization exercise retrieves the nearest phrase using TF-IDF
word and word-pair similarity. It checks the vocabulary, the winning score,
the margin over the next class and the stated boundary conditions. User text
never becomes executable code. Only five fixed assertion templates can appear.

| Intent | Expected flag behavior |
| --- | --- |
| Exclusive | Full and empty cannot both be asserted |
| Overflow | A write alone at full leaves full asserted |
| Underflow | A read alone at empty leaves empty asserted |
| Both at full | Full clears on the next sample |
| Both at empty | Empty clears on the next sample |

On ten hand-written paraphrases excluded from the 15 training phrases,
nine selected the intended template and one abstained. A constant guess gets
two right. This small sample cannot establish general language accuracy.
Check the polarity, clock, reset and FIFO semantics before using a candidate.
A trigger cover shows whether its stimulus was seen. The queue scoreboard
handles data ordering separately.
