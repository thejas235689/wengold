"""DQN and PPO for verification ordering.

The point of these tests is not that the agents win — on this reward the greedy
heuristic is strong and the honest report says so. It is that they *learn*, that
the policy is not degenerate from initialisation, and that PPO's clip is real
rather than an approximation that quietly drops it.
"""
import math
import random

import numpy as np

import pytest

from wengold.learn.rl import (Instance, OrderingEnv, evaluate, evaluate_random,
                              greedy_ratio, random_policy)
from wengold.learn.rl_deep import (ALGORITHMS, DQN, PPO, _softmax_col, compare,
                                   policy_loss_ppo, train_dqn, train_ppo)


def make(seed: int, n: int = 6) -> Instance:
    rng = random.Random(seed)
    costs = [rng.uniform(1, 10) for _ in range(n)]
    settles = []
    for i in range(n):
        s = {i}
        for j in range(n):
            if j != i and rng.random() < 0.35:
                s.add(j)
        settles.append(s)
    return Instance(name=f"i{seed}", costs=costs, settles=settles,
                    all_results=n, budget=sum(costs) * 0.7, note="synthetic")


# -- the bug that made PPO inert -------------------------------------------
def test_the_policy_softmax_is_over_candidates_not_columns():
    """The autograd softmax normalises across columns; on an N×1 tensor that is a
    softmax over one element, so every probability was 1.0 and the policy was
    deterministic from initialisation."""
    p = PPO(seed=0)
    env = OrderingEnv(make(0))
    env.reset()
    probs = p._probs([env.features(a) for a in env.candidates()])
    assert abs(sum(probs) - 1.0) < 1e-9, probs
    assert max(probs) < 0.99, f"the policy is degenerate at init: {probs}"
    assert len(probs) == len(env.candidates())


# -- the clip is real ------------------------------------------------------
def test_ppo_loss_clips_and_does_not_reward_moving_far():
    from wengold.learn.autograd import Tensor, backward

    # one decision, two candidates, the chosen one is row 0
    logits = Tensor([[0.0], [0.0]], requires_grad=True)
    loss = policy_loss_ppo(logits, [0], [math.log(0.5)], [1.0], clip=0.2)
    backward(loss)
    assert logits.grad is not None
    assert abs(float(logits.grad.sum())) < 1e-9, "gradient must be balanced"


def test_rollout_stores_log_probability_for_unchanged_policy():
    agent = PPO(seed=0)
    decisions = agent.rollout(OrderingEnv(make(42)))['decisions']
    assert len(decisions) >= 1
    for d in decisions:
        assert d['logp'] == pytest.approx(math.log(d['probs'][d['row']]), abs=1e-12)
        # Before any update the importance ratio must be exactly one.
        logits = agent._logits(d['feats'])
        loss = policy_loss_ppo(logits, [d['row']], [d['logp']], [1.0])
        assert loss.data.item() == pytest.approx(-1.0, abs=1e-12)


@pytest.mark.parametrize('advantage', [1.0, -1.0])
def test_ppo_descent_moves_probability_in_correct_direction(advantage):
    from wengold.learn.autograd import Tensor, backward
    logits = Tensor([[0.0], [0.0]], requires_grad=True)
    loss = policy_loss_ppo(logits, [0], [math.log(0.5)], [advantage])
    backward(loss)
    np.testing.assert_allclose(logits.grad[:, 0], [-0.5 * advantage, 0.5 * advantage], atol=1e-12)
    after = logits.data - 0.1 * logits.grad
    prob = np.exp(after[0, 0]) / np.exp(after).sum()
    assert (prob > 0.5) == (advantage > 0)


@pytest.mark.parametrize('old_prob,advantage,clipped', [
    (0.25, 1.0, True),   # positive advantage, ratio > 1+clip
    (0.8, -1.0, True),   # negative advantage, ratio < 1-clip
    (0.8, 1.0, False),   # positive advantage still penalizes an undershoot
    (0.25, -1.0, False), # negative advantage still penalizes an overshoot
])
def test_ppo_clipping_is_one_sided(old_prob, advantage, clipped):
    from wengold.learn.autograd import Tensor, backward
    logits = Tensor([[0.0], [0.0]], requires_grad=True)
    loss = policy_loss_ppo(logits, [0], [math.log(old_prob)], [advantage])
    backward(loss)
    ratio = 0.5 / old_prob
    expected = -min(ratio * advantage, np.clip(ratio, 0.8, 1.2) * advantage)
    assert loss.data.item() == pytest.approx(expected)
    want = np.zeros(2) if clipped else np.array([-0.5, 0.5]) * ratio * advantage
    np.testing.assert_allclose(logits.grad[:, 0], want, atol=1e-12)


def test_ppo_repeated_actions_and_upstream_gradient_match_finite_difference():
    from wengold.learn.autograd import Tensor, backward, scale
    # Nonuniform logits, repeated rows, mixed signs, active/inactive clipping,
    # and a non-unit upstream adjoint. Independent scalar objective below.
    x = np.array([0.1, 0.2, 0.3])
    actions = [1, 1, 0, 2, 1]
    old_p = [0.35, 0.37, 0.12, 0.51, 0.2]
    adv = [0.5, -0.2, 0.9, -0.7, -0.8]
    old_logp = [math.log(p) for p in old_p]
    def oracle(v):
        probs = [math.exp(float(z)) for z in v]
        total = sum(probs)
        terms = []
        for idx, prob, a in zip(actions, old_p, adv):
            r = probs[idx] / total / prob
            terms.append(min(r * a, max(0.8, min(1.2, r)) * a))
        return -2.3 * sum(terms) / len(terms)
    logits = Tensor(x.reshape(-1, 1), requires_grad=True)
    loss = scale(policy_loss_ppo(logits, actions, old_logp, adv), 2.3)
    backward(loss)
    assert loss.data.item() == pytest.approx(oracle(x))
    h = 1e-6
    want = []
    for i in range(len(x)):
        step = np.zeros_like(x); step[i] = h
        want.append((oracle(x + step) - oracle(x - step)) / (2 * h))
    np.testing.assert_allclose(logits.grad[:, 0], want, rtol=1e-6, atol=1e-8)


def test_ppo_loss_accepts_the_right_shape():
    from wengold.learn.autograd import Tensor
    logits = Tensor([[0.1], [0.2], [0.3]], requires_grad=True)
    loss = policy_loss_ppo(logits, [1], [0.33], [0.5])
    assert loss.data.shape == (1, 1)


# -- both agents learn -----------------------------------------------------
# 250 episodes is the budget at which both agents reliably beat random on this
# family. At 40 DQN is *worse* than random (21.02 vs 20.70) — an undertrained
# agent is a real outcome, not a test to be tuned away, so the budget is stated
# here rather than hidden in a helper.
EPISODES = 250


@pytest.mark.parametrize("train_fn", [train_dqn, train_ppo])
def test_a_trained_agent_beats_random(train_fn):
    train = [make(s) for s in range(24)]
    test = [make(700 + s) for s in range(8)]
    learned = evaluate(None, test, agent=train_fn(train, episodes=EPISODES, seed=0))
    # One random draw over eight instances can beat the trained policy by
    # chance. Compare against a fixed ensemble rather than the process RNG.
    rnd = evaluate_random(test, seed=0, trials=32)
    assert learned["mean_cost"] < rnd["mean_cost"], (
        f"{train_fn.__name__}: {learned['mean_cost']:.2f} vs random "
        f"{rnd['mean_cost']:.2f}")


def test_random_baseline_uses_its_seed_not_global_state():
    instances = [make(700 + i) for i in range(8)]
    original = random.getstate()
    try:
        random.seed(28)
        before = random.getstate()
        first = evaluate(random_policy, instances, seed=2)
        ensemble = evaluate_random(instances, seed=2)
        assert random.getstate() == before
        random.seed(184)
        assert evaluate(random_policy, instances, seed=2) == first
        assert evaluate_random(instances, seed=2) == ensemble
        assert evaluate(random_policy, instances, seed=3) != first
    finally:
        random.setstate(original)
    assert ensemble["n"] == len(instances)
    assert ensemble["trials"] == 32


def test_more_episodes_do_not_make_it_worse():
    """The learning curve must go the right way, or 'it learns' is a claim with
    nothing behind it."""
    train = [make(s) for s in range(16)]
    test = [make(800 + s) for s in range(6)]
    short = evaluate(None, test, agent=train_dqn(train, episodes=40, seed=0))
    long_ = evaluate(None, test, agent=train_dqn(train, episodes=250, seed=0))
    assert long_["mean_cost"] < short["mean_cost"], (
        f"40 ep {short['mean_cost']:.2f} -> 250 ep {long_['mean_cost']:.2f}")


def test_the_agent_is_deterministic_under_greedy_acting():
    """Two greedy runs on the same instance must pick the same order."""
    agent = train_dqn([make(s) for s in range(8)], episodes=60, seed=0)
    env = OrderingEnv(make(42))
    first = _greedy_order(agent, env)
    second = _greedy_order(agent, env)
    assert first == second


def _greedy_order(agent, env):
    env.reset()
    order = []
    for _ in range(len(env.inst.costs) + 1):
        cands = env.candidates()
        if not cands:
            break
        a = agent.act(env, greedy=True)
        order.append(a)
        _, _, done = env.step(a)
        if done:
            break
    return order


# -- the comparison is honest ---------------------------------------------
def test_compare_reports_every_baseline_and_algorithm():
    train = [make(s) for s in range(12)]
    test = [make(900 + s) for s in range(4)]
    rows = compare(train, test, episodes=20, seed=0, algos=["linear", "dqn", "ppo"])
    names = [n for n, _ in rows]
    for required in ("random", "cheapest first", "greedy ratio"):
        assert required in names, names
    assert len(rows) >= 6, names
    # a failed training run is a row, not a silent omission
    for _n, res in rows:
        assert "mean_cost" in res


def test_an_unknown_algorithm_is_refused():
    with pytest.raises(ValueError):
        compare([make(0)], [make(1)], episodes=1, algos=["nope"])


def test_algorithms_are_named():
    assert set(ALGORITHMS) == {"linear", "dqn", "ppo"}
