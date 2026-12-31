# PPO correctness and reproducible local CPU evidence

A rollout must record the behavior policy's **log** probability of the selected
candidate. Otherwise the new/old importance ratio is not one before any update.
On the previous implementation, a probability of 0.317066 was stored where its
logarithm, −1.148645, was needed; the unchanged-policy ratio was 0.230914.
The clipped loss's manual derivative also had the opposite sign, replaced
rather than accumulated repeated selected-row contributions, and ignored an
upstream multiplier. These errors can alter training even when a benchmark
looks better than random.

The new tests compare against the mathematical objective, cover positive and
negative advantages with both active and inactive clipping, and compare a
repeated-action batch's gradient with independent finite differences. Six of
eight added test cases failed on the prior implementation. Both previously
clipped (zero-gradient) cases passed. The repaired implementation passes all
19 tests in `tests/test_rl_deep.py`, retaining the original DQN and PPO training
checks against the seeded random ensemble.

Reproduce the actual CPU training comparison with Python 3.12 and NumPy 2.6:

```sh
OPENBLAS_NUM_THREADS=1 python -m pytest -q tests/test_rl_deep.py
OPENBLAS_NUM_THREADS=1 python - <<'PY'
import json, runpy
from wengold.learn.rl_deep import compare
make = runpy.run_path('tests/test_rl_deep.py')['make']
print(json.dumps(compare([make(i) for i in range(24)],
                         [make(700+i) for i in range(8)],
                         episodes=250, seed=0), indent=2))
PY
```

The costs and coverage relationships in this particular test are synthetic:

| Policy | Held-out mean cost | Settled |
|---|---:|---:|
| Random (32 independent streams) | 20.421 | 97.07% |
| Cheapest first | 18.206 | 100.00% |
| Greedy ratio | 12.541 | 100.00% |
| Linear Q-learning | 20.883 | 95.83% |
| DQN | 17.393 | 97.92% |
| PPO | 17.660 | 100.00% |

Another actual run used WENGOLD's public example source graph (25 instances,
16 train and 9 held out), still with synthetic execution costs:

```sh
OPENBLAS_NUM_THREADS=1 python -m wengold.cli learn rl examples --backend regex --algo all --episodes 250 --seed 0
```

| Policy | Mean cost | Settled (CLI rounded) |
|---|---:|---:|
| Random | 31.98 | 73% |
| Cheapest first | 33.59 | 85% |
| Greedy ratio | 32.65 | 100% |
| Linear Q-learning | 33.86 | 71% |
| DQN | 32.84 | 85% |
| PPO | 32.08 | 52% |

The greedy heuristic remains the recommendation on both datasets. Cheaper
execution that leaves results unresolved is not success. These are real local
training runs on small discrete ordering problems, not evidence of general
RL superiority, production timing estimates, continuous-action PPO, or RTL
sign-off. No external language-model service or GPU is needed for the tests.
