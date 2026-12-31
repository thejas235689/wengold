"""DQN and PPO for verification ordering.

`rl.py` learns a **linear** action-value: Q(s, a) = w · φ(s, a), one weight per
feature. That is a strong baseline for a small state and it generalises across
instances, but it can only express a linear preference — it cannot learn "settle
a lot, unless it is the most expensive one and something cheap remains".

This module adds the two function approximators that can:

  * **DQN** — a small MLP Q-network, with a replay buffer and a target network.
    Off-policy, value-based, discrete actions only.
  * **PPO** — a policy network trained on the clipped surrogate objective.
    On-policy, and it never sees a value target for the policy itself.

Both run on the repository's own autograd; there is no torch dependency.

Three things are deliberate, because a benchmark that flatters its own model is
worthless:

  1. **Every agent is measured on the same held-out instances**, and against
     `greedy_ratio`, which is the obvious heuristic. On this reward greedy is
     strong, and the honest answer is often "use the heuristic".
  2. **A policy that does not beat the baseline is reported as such**, with the
     number attached.
  3. **The continuous-action claim for PPO is not exercised here.** The action
     space is "which of these checks to run", which is discrete. PPO *supports*
     continuous actions in general; this environment does not have them, and
     pretending otherwise would be a claim with no test behind it.
"""
from __future__ import annotations

import random
from collections import deque

from .autograd import (Tensor, add_bias, backward, matmul, mean_rows, relu,
                       scale, sgd_step, softmax)
from .rl import (Q_KEYS, Q_SCALE, LinearQ, OrderingEnv, greedy_ratio,
                 cheapest_first, evaluate_random, _run, evaluate)

__all__ = ["DQN", "PPO", "train_dqn", "train_ppo", "ALGORITHMS",
           "compare", "policy_loss_ppo"]

N_FEATURES = len(Q_KEYS)
HIDDEN = 16


def _norm(feats: list[float]) -> list[float]:
    """The same scaling the linear agent uses, so the comparison is like-for-like."""
    return [f / s for f, s in zip(feats, Q_SCALE)]


def _softmax_col(z: Tensor) -> list[float]:
    """Softmax over the *candidates* (rows of an N×1 tensor).

    The autograd's `softmax` normalises across columns, which for an N×1 matrix
    is a softmax over one element — it returns 1.0 for every row, so the policy
    was deterministic from initialisation and PPO never had a gradient to learn
    from. Transposing makes the row-softmax the one we want.
    """
    from .autograd import softmax, transpose
    return [float(v) for v in softmax(transpose(z)).data[0, :]]


def _stack(rows: list[list[float]]) -> Tensor:
    """A batch of feature vectors as an (N × F) tensor."""
    return Tensor([_norm(r) for r in rows], requires_grad=False)


# ---------------------------------------------------------------------------
# DQN
# ---------------------------------------------------------------------------
class DQN:
    """Q(s, a) from an MLP over the candidate's features.

    The network maps one candidate's features to one scalar, exactly like the
    linear agent, so the two are directly comparable. A replay buffer breaks the
    correlation between consecutive picks, and a target network stops the
    bootstrap from chasing its own tail — both are what make this a DQN rather
    than an online Q-regressor.
    """

    def __init__(self, hidden: int = HIDDEN, lr: float = 0.01,
                 gamma: float = 0.98, epsilon: float = 0.2,
                 buffer: int = 4000, batch: int = 32, target_every: int = 60,
                 seed: int = 0):
        self.lr, self.gamma, self.epsilon = lr, gamma, epsilon
        self.batch, self.target_every = batch, target_every
        self.rng = random.Random(seed)
        self.memory: deque = deque(maxlen=buffer)
        self.updates = 0

        self.W1 = Tensor.randn(N_FEATURES, hidden, scale=0.5, seed=seed)
        self.b1 = Tensor.zeros(1, hidden, requires_grad=True)
        self.W2 = Tensor.randn(hidden, 1, scale=0.5, seed=seed + 1)
        self.b2 = Tensor.zeros(1, 1, requires_grad=True)
        self.params = [self.W1, self.b1, self.W2, self.b2]
        # a frozen copy, refreshed on a schedule
        self.tW1, self.tb1, self.tW2, self.tb2 = (self._copy(p) for p in self.params)
        self.target = [self.tW1, self.tb1, self.tW2, self.tb2]

    @staticmethod
    def _copy(p: Tensor) -> Tensor:
        return Tensor(p.data.copy(), requires_grad=False)

    def _sync_target(self):
        for live, frozen in zip(self.params, self.target):
            frozen.data[...] = live.data

    def _q(self, feats: list[float], target: bool = False) -> float:
        W1, b1, W2, b2 = self.target if target else self.params
        x = Tensor([_norm(feats)], requires_grad=False)
        h = relu(add_bias(matmul(x, W1), b1))
        q = add_bias(matmul(h, W2), b2)
        return float(q.data[0, 0])

    def act(self, env: OrderingEnv, greedy: bool = False) -> int:
        cands = env.candidates()
        if not cands:
            return -1
        if not greedy and self.rng.random() < self.epsilon:
            return self.rng.choice(cands)
        return max(cands, key=lambda a: self._q(env.features(a)))

    def remember(self, feats, reward, next_feats, done):
        self.memory.append((feats, reward, next_feats, done))

    def learn(self):
        if len(self.memory) < self.batch:
            return
        batch = self.rng.sample(self.memory, self.batch)
        # targets are computed first, under no_grad, then used as constants: the
        # bootstrap must not differentiate through itself
        rows, targets = [], []
        for feats, reward, next_feats, done in batch:
            best_next = (max((self._q(f, target=True) for f in next_feats),
                             default=0.0) if next_feats and not done else 0.0)
            rows.append(feats)
            targets.append(reward + (0.0 if done else self.gamma * best_next))

        x = _stack(rows)
        h = relu(add_bias(matmul(x, self.W1), self.b1))
        q = add_bias(matmul(h, self.W2), self.b2)

        # MSE against the frozen targets
        import numpy as np
        want = np.asarray(targets, dtype=float).reshape(-1, 1)
        diff = q.data - want
        loss = Tensor(np.array([[float((diff ** 2).mean())]]), q.requires_grad, (q,))

        def _backward():
            if q.requires_grad:
                q.grad += (2.0 / diff.size) * diff

        loss._backward = _backward
        for p in self.params:
            p.zero_grad()
        backward(loss)
        sgd_step(self.params, self.lr)
        self.updates += 1
        if self.updates % self.target_every == 0:
            self._sync_target()

    def decay(self, factor: float = 0.995, floor: float = 0.05):
        self.epsilon = max(floor, self.epsilon * factor)


# ---------------------------------------------------------------------------
# PPO
# ---------------------------------------------------------------------------
def _log_probs(logits: Tensor):
    """Stable log-softmax over candidate rows, including very unlikely picks."""
    import numpy as np
    shifted = logits.data - logits.data.max(axis=0, keepdims=True)
    return shifted - np.log(np.exp(shifted).sum(axis=0, keepdims=True))


def policy_loss_ppo(logits: Tensor, actions: list[int],
                    old_logp: list[float], advantages: list[float],
                    clip: float = 0.2) -> Tensor:
    """The clipped surrogate objective, as a real autograd node.

    L = -mean( min( r·A, clip(r, 1-ε, 1+ε)·A ) ),  r = exp(logp_new - logp_old)

    Written as an op rather than approximated by a scaled cross-entropy: the clip
    is the whole point of PPO, and a version that quietly drops it is just
    REINFORCE with extra steps.
    """
    import numpy as np

    # normalise across the candidates (rows), not across the single column
    logp = _log_probs(logits)                  # (N, 1)
    probs = np.exp(logp)

    idx = np.asarray(actions, dtype=int)
    new_logp = logp[idx, 0]                    # (M,)
    adv = np.asarray(advantages, dtype=float)
    old = np.asarray(old_logp, dtype=float)
    ratio = np.exp(new_logp - old)

    unclipped = ratio * adv
    clipped = np.clip(ratio, 1.0 - clip, 1.0 + clip) * adv
    obj = np.minimum(unclipped, clipped)
    loss_val = -float(obj.mean())

    node = Tensor(np.array([[loss_val]]), logits.requires_grad, (logits,))

    def _backward():
        if not logits.requires_grad:
            return
        # d/d(logp_new): only the branch that won the min contributes
        use_unclipped = unclipped <= clipped
        coef = np.where(use_unclipped, adv * ratio, 0.0) / max(len(idx), 1)
        # dL/d(logp_i) = -coef. A batch can select the same row more than
        # once; use scatter-add instead of overwriting repeated indices.
        g_full = np.zeros_like(logp)
        np.add.at(g_full[:, 0], idx, -coef)
        # softmax Jacobian: d logp_i / d z_j = δij - p_j.
        # vjp = g - p sum(g), not its negative. Honor the upstream adjoint.
        logits.grad += node.grad.item() * (g_full - probs * g_full.sum())

    node._backward = _backward
    return node


class PPO:
    """A policy network over the candidate set, trained on the clipped objective.

    On-policy: a rollout is collected with the current policy, its returns are
    computed, and the policy is updated on that batch before it is thrown away.
    """

    def __init__(self, hidden: int = HIDDEN, lr: float = 0.02,
                 gamma: float = 0.98, clip: float = 0.2, epochs: int = 4,
                 seed: int = 0):
        self.lr, self.gamma, self.clip, self.epochs = lr, gamma, clip, epochs
        self.rng = random.Random(seed)
        self.W1 = Tensor.randn(N_FEATURES, hidden, scale=0.5, seed=seed)
        self.b1 = Tensor.zeros(1, hidden, requires_grad=True)
        self.Wp = Tensor.randn(hidden, 1, scale=0.5, seed=seed + 1)
        self.bp = Tensor.zeros(1, 1, requires_grad=True)
        self.params = [self.W1, self.b1, self.Wp, self.bp]

    def _logits(self, rows: list[list[float]]) -> Tensor:
        x = _stack(rows)
        h = relu(add_bias(matmul(x, self.W1), self.b1))
        return add_bias(matmul(h, self.Wp), self.bp)

    def _probs(self, rows: list[list[float]]) -> list[float]:
        return _softmax_col(self._logits(rows))

    def act(self, env: OrderingEnv, greedy: bool = False) -> int:
        cands = env.candidates()
        if not cands:
            return -1
        if greedy:
            probs = self._probs([env.features(a) for a in cands])
            return cands[max(range(len(cands)), key=lambda i: probs[i])]
        probs = self._probs([env.features(a) for a in cands])
        r, acc = self.rng.random(), 0.0
        for a, p in zip(cands, probs):
            acc += p
            if r <= acc:
                return a
        return cands[-1]

    def rollout(self, env: OrderingEnv) -> dict:
        """One episode: each decision's candidates, the pick, and its probability.

        The candidate *actions* are recorded alongside their features, so the
        chosen row can be located by identity rather than by comparing float
        vectors — two candidates can share a feature vector, and matching on
        values silently trains on the wrong action.
        """
        import numpy as np

        env.reset()
        decisions = []          # per step: {cands, feats, probs, pick, row}
        rewards = []
        for _ in range(len(env.inst.costs) + 1):
            cands = env.candidates()
            if not cands:
                break
            feats = [env.features(a) for a in cands]
            # Record the actual log probability from the behavior policy,
            # not its probability. This makes ratio=1 before the first
            # update and avoids clamping small but valid probabilities.
            log_probs = _log_probs(self._logits(feats))[:, 0]
            probs = [float(p) for p in np.exp(log_probs)]
            r, acc = self.rng.random(), 0.0
            # If rounding leaves a tiny residual mass, choose the last row
            # with positive mass, not an impossible (underflowed) action.
            row = max(i for i, p in enumerate(probs) if p > 0)
            for i, p in enumerate(probs):
                acc += p
                if r < acc:
                    row = i
                    break
            pick = cands[row]
            decisions.append({"cands": cands, "feats": feats, "probs": probs,
                              "pick": pick, "row": row,
                              "logp": float(log_probs[row])})
            _, reward, done = env.step(pick)
            rewards.append(reward)
            if done:
                break
        return {"decisions": decisions, "rewards": rewards,
                "cost": sum(env.inst.costs[d["pick"]] for d in decisions)}

    def update(self, traj: dict):
        """Monte-Carlo returns, then the clipped surrogate for a few epochs."""
        rewards = traj["rewards"]
        returns, running = [], 0.0
        for r in reversed(rewards):
            running = r + self.gamma * running
            returns.append(running)
        returns.reverse()
        # a constant baseline: the cheapest variance reduction that cannot bias
        mean_ret = sum(returns) / max(len(returns), 1)
        adv = [r - mean_ret for r in returns]

        decisions = traj["decisions"]
        for _epoch in range(self.epochs):
            for d, a in zip(decisions, adv):
                logits = self._logits(d["feats"])
                loss = policy_loss_ppo(logits, [d["row"]], [d["logp"]], [a],
                                       clip=self.clip)
                for p in self.params:
                    p.zero_grad()
                backward(loss)
                sgd_step(self.params, self.lr)


def train_dqn(instances, episodes: int = 600, seed: int = 0,
              lr: float = 0.01) -> DQN:
    agent = DQN(lr=lr, seed=seed)
    for ep in range(episodes):
        if not instances:
            break
        inst = instances[ep % len(instances)]
        env = OrderingEnv(inst)
        env.reset()
        for _ in range(len(inst.costs) + 1):
            cands = env.candidates()
            if not cands:
                break
            a = agent.act(env)
            before = env.features(a)
            _, reward, done = env.step(a)
            nxt = [env.features(x) for x in env.candidates()] or None
            agent.remember(before, reward, nxt, done)
            agent.learn()
            if done:
                break
        if ep > episodes // 2:
            agent.decay()
    return agent


def train_ppo(instances, episodes: int = 600, seed: int = 0,
              lr: float = 0.02) -> PPO:
    agent = PPO(lr=lr, seed=seed)
    for ep in range(episodes):
        if not instances:
            break
        inst = instances[ep % len(instances)]
        env = OrderingEnv(inst)
        traj = agent.rollout(env)
        if traj["decisions"]:
            agent.update(traj)
    return agent


ALGORITHMS = {
    "linear": ("linear Q-learning (tabular weights)", LinearQ),
    "dqn": ("DQN (MLP Q-network, replay, target net)", DQN),
    "ppo": ("PPO (clipped policy gradient)", PPO),
}


def compare(instances, test_set, episodes: int = 600, seed: int = 0,
            algos: list[str] | None = None) -> list[tuple[str, dict]]:
    """Every baseline and every requested agent, on the same held-out set.

    Returns rows in a stable order so a caller can print them directly. A row
    whose cost is worse than `greedy ratio` is a losing method, and the caller is
    expected to say so.
    """
    from . import rl as _rl

    algos = algos or ["linear", "dqn", "ppo"]
    rows: list[tuple[str, dict]] = [
        ("random", evaluate_random(test_set, seed=seed)),
        ("cheapest first", evaluate(cheapest_first, test_set)),
        ("greedy ratio", evaluate(greedy_ratio, test_set)),
    ]
    for name in algos:
        if name not in ALGORITHMS:
            raise ValueError(f"unknown algorithm {name!r}; "
                             f"choose from {sorted(ALGORITHMS)}")
        label, cls = ALGORITHMS[name]
        try:
            if name == "linear":
                agent = _rl.train(instances, episodes=episodes, seed=seed)
                res = evaluate(None, test_set, agent=agent)
            elif name == "dqn":
                agent = train_dqn(instances, episodes=episodes, seed=seed)
                res = evaluate(None, test_set, agent=agent)
            else:
                agent = train_ppo(instances, episodes=episodes, seed=seed)
                res = evaluate(None, test_set, agent=agent)
        except Exception as exc:                                 # noqa: BLE001
            # a failed training run is reported, never silently dropped from the
            # table — a missing row reads as "no difference"
            rows.append((label, {"error": f"{type(exc).__name__}: {exc}",
                                 "mean_cost": float("nan"), "mean_settled": 0.0,
                                 "n": 0}))
            continue
        rows.append((label, res))
    return rows
