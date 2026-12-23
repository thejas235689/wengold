"""End-to-end behavior and independent oracles for WENGOLD's DV experiments."""
import json
from pathlib import Path
import subprocess
import sys

import pytest

from examples.verification_ml.replay import generate
from wengold.cli import main
from wengold.learn import beal_agent, fermat_agent, poincare_agent
from wengold.learn.verification_ml import systemverilog


@pytest.mark.parametrize("width", beal_agent.WIDTHS)
def test_overflow_scores_and_controls(width):
    r = beal_agent.run(width)
    assert width not in r["train_widths"]
    assert r["lower_bound"]["false_positives"] == 0
    for label in ("metrics", "threshold", "lower_bound"):
        m = r[label]
        errors = m["false_negatives"] + m["false_positives"]
        assert m["accuracy"] == 1 - errors / r["test_size"]
    wrap, exact, *scored = r["vectors"]
    assert wrap["alias"] and wrap["overflow"] and wrap["lhs_word"] == wrap["rhs_word"] == 8
    assert not exact["alias"] and exact["lhs"] == exact["rhs"] == 16
    assert scored and all(0 <= v["score"] <= 1 for v in scored)
    assert len(set(tuple(v["terms"]) for v in r["vectors"])) == len(r["vectors"])
    for v in r["vectors"]:
        a, x, b, y, c, z = v["terms"]
        modulus = 1 << width
        assert v["lhs_word"] == (pow(a, x, modulus) + pow(b, y, modulus)) % modulus
        assert v["rhs_word"] == pow(c, z, modulus)
    assert systemverilog(r).count("check_power(") == len(r["vectors"])


@pytest.mark.parametrize("depth", poincare_agent.DEPTHS)
def test_policy_independent_replay(depth):
    r = poincare_agent.run(depth, seed=9)
    assert r["success"]
    assert r["shortest_cycles"] == 2 * depth + 1 == len(r["trace"])
    queue = []
    hit = []
    for row in r["trace"]:
        n = len(queue)
        assert n == row["before"]
        if row["wr_en"] and row["rd_en"] and n in (0, depth):
            hit.append((n, row["hit"]))
        if row["rd_en"] and n:
            queue.pop(0)
        if row["wr_en"] and n < depth:
            queue.append(row["wr_data"])
        assert row["after"] == len(queue)
    assert hit == [(depth, "full"), (0, "empty")]
    assert queue == [len(r["trace"])]


def test_short_training_miss_is_never_replaced_by_bfs(capsys):
    r = poincare_agent.run(episodes=1)
    assert not r["success"] and len(r["trace"]) == r["horizon"]
    assert r["random_hits"] == poincare_agent.run()["random_hits"]
    assert main(["learn", "poincare", "--episodes", "1", "--emit-sv"]) == 1
    assert not capsys.readouterr().out


def test_template_retrieval_and_evaluation():
    train, test = set(), set()
    for key, (trigger, assertion, phrases, held_out) in fermat_agent.INTENTS.items():
        train.update(phrases)
        test.update(held_out)
        for sentence in phrases:
            r = fermat_agent.run(sentence)
            assert r["status"] == "review" and r["intent"] == key
            assert assertion in r["sva"] and trigger in r["sva"]
            assert r["sva"].count("@(posedge clk) disable iff (!rst_n)") == 2
    assert train.isdisjoint(test)
    r = fermat_agent.run()
    assert r["correct"] > r["majority_correct"]
    assert r["correct"] + r["abstentions"] <= r["test_size"] == len(test)


@pytest.mark.parametrize("text", [
    "Reset the SPI controller", "Assert full and empty together",
    "Never reject a write to a full FIFO without a read",
    "Accept a write to a full FIFO without a read",
    "Reject a write to a full FIFO without a read for two cycles",
    "Ignore a push if full and there is no pop; $finish",
    "When full accept only the write if both enables are high",
])
def test_unsupported_sentences_are_not_code(text, capsys):
    r = fermat_agent.run(text)
    assert r["status"] == "abstain" and not systemverilog(r)
    assert main(["learn", "fermat", "--requirement", text, "--emit-sv"]) == 1
    assert not capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ["poincare", "--depth", "3"], ["poincare", "--episodes", "10001"],
    ["beal", "--width", "0"], ["fermat", "--requirement", "a" * 241],
    ["fermat", "--requirement", "  "], ["beal", "--requirement", "write"],
    ["poincare", "extra.sv"], ["rh", "--emit-sv"],
])
def test_invalid_cli_args(argv, capsys):
    assert main(["learn", *argv]) == 2
    result = capsys.readouterr()
    assert result.err and not result.out


@pytest.mark.parametrize("task", ["beal", "poincare", "fermat"])
def test_cli_without_site_packages(task, tmp_path, capsys, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    args = ["learn", task, "--json"]
    process = subprocess.run([sys.executable, "-E", "-S", "-m", "wengold.cli", *args],
                             cwd=root, check=True, text=True, capture_output=True)
    monkeypatch.chdir(tmp_path)
    assert main(args) == 0
    report = json.loads(process.stdout)
    assert report == json.loads(capsys.readouterr().out)
    assert main(["learn", task, "--emit-sv"]) == 0
    assert capsys.readouterr().out.strip() == systemverilog(report)
    assert not list(tmp_path.iterdir())


def test_replay_uses_the_exported_fragments():
    source = generate()
    assert "// INSERT_" not in source
    for report in [beal_agent.run(), poincare_agent.run(), fermat_agent.run()]:
        assert systemverilog(report) in source
    assert source.count("assert property") == source.count("cover property") == 5
