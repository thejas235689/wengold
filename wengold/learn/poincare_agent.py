"""Tabular Q-learning for two ordered coverage points in a synchronous FIFO.

The connection to Smooth 4D Poincaré is an analogy to searching a graph
of permitted moves. The state here is completely defined by the FIFO demo.
"""
from __future__ import annotations

from collections import deque
import random

DEPTHS = (2, 4, 8, 16)
ACTIONS = ((0, 0), (1, 0), (0, 1), (1, 1))
START = (0, 0)


def transition(depth, state, action):
    count, phase = state
    wr, rd = action
    # Both enables use flags sampled *before* the rising edge.
    push, pop = wr and count < depth, rd and count > 0
    if wr and rd and ((phase == 0 and count == depth) or (phase == 1 and not count)):
        phase += 1
    return count + push - pop, phase


def _shortest(depth):
    queue = deque([(START, 0)])
    seen = {START}
    while queue:
        state, cost = queue.popleft()
        for action in ACTIONS:
            nxt = transition(depth, state, action)
            if nxt[1] == 2:
                return cost + 1
            if nxt not in seen:
                queue.append((nxt, cost + 1))
                seen.add(nxt)
    raise ValueError("unreachable coverage points")


def run(depth=4, episodes=2000, seed=0):
    if depth not in DEPTHS or not 1 <= episodes <= 10000:
        raise ValueError(f"choose a FIFO depth from {DEPTHS} and 1 to 10000 episodes")
    rng = random.Random(seed)
    horizon = 6 * depth + 8
    q = {(n, phase): [0.0] * 4 for n in range(depth + 1) for phase in range(2)}

    def greedy(state):
        values = q[state]
        return values.index(max(values))

    steps = 0
    for _ in range(episodes):
        state = START
        for _ in range(horizon):
            i = rng.randrange(4) if rng.random() < 0.25 else greedy(state)
            nxt = transition(depth, state, ACTIONS[i])
            steps += 1
            # A cycle costs one unit. Give a bonus for each new coverage point.
            target = -1.0 + (5.0 if nxt[1] > state[1] else 0.0)
            if nxt[1] < 2:
                target += 0.98 * max(q[nxt])
            q[state][i] += 0.45 * (target - q[state][i])
            state = nxt
            if state[1] == 2:
                break

    state = START
    trace = []
    for cycle in range(1, horizon + 1):
        action = ACTIONS[greedy(state)]
        nxt = transition(depth, state, action)
        hit = ("full" if state[1] == 0 else "empty") if nxt[1] > state[1] else None
        trace.append(dict(cycle=cycle, wr_en=action[0], rd_en=action[1],
                          wr_data=cycle, before=state[0], after=nxt[0], hit=hit))
        state = nxt
        if state[1] == 2:
            break
    success = state[1] == 2

    # Independent stream so changing the training budget leaves this baseline fixed.
    baseline = random.Random(seed + 1)
    random_hits = 0
    trials = 128
    for _ in range(trials):
        state = START
        for _ in range(horizon):
            state = transition(depth, state, baseline.choice(ACTIONS))
            if state[1] == 2:
                random_hits += 1
                break
    shortest = _shortest(depth)
    outcome = f"Both targets in {len(trace)} cycles" if success else "Target missed"
    return {
        "agent": "Smooth 4D Poincaré · FIFO search", "depth": depth, "seed": seed,
        "episodes": episodes, "training_steps": steps, "horizon": horizon,
        "success": success, "trace": trace, "shortest_cycles": shortest,
        "random_hits": random_hits, "random_trials": trials,
        "summary": (f"{outcome}     BFS minimum {shortest}     "
                    f"Random hits {random_hits}/{trials} within {horizon} cycles"),
        "scope": (f"Q-learning used {steps:,} training steps on the same FIFO model. "
                  "Replay simultaneous requests at full and then empty against the RTL."),
    }
