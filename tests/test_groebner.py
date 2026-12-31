import pytest

from wengold.groebner import groebner_basis


def test_groebner_basis_simple_linear_ideal():
    # <x + y, y^2 - 1> over F_5; lex x > y gives x + y, y^2 - 1.
    result = groebner_basis(
        [{(1, 0): 1, (0, 1): 1}, {(0, 2): 1, (0, 0): -1}],
        ["x", "y"], 5)
    assert result["status"] == "EXACT_GROEBNER_BASIS_OVER_FINITE_FIELD"
    assert len(result["basis"]) == 2
    assert result["processed_pairs"] >= 1


def test_zero_coefficients_are_removed():
    result = groebner_basis([{(1,): 5, (0,): 1}], ["x"], 5)
    assert result["basis"] == [[{"exponents": [0], "coefficient": 1}]]


def test_rejects_composite_modulus():
    with pytest.raises(ValueError, match="prime"):
        groebner_basis([{(1,): 1}], ["x"], 9)


def test_rejects_bad_exponent_shape():
    with pytest.raises(ValueError, match="exponent"):
        groebner_basis([{(1, 2): 1}], ["x"], 5)


def test_pair_budget_is_enforced():
    with pytest.raises(ValueError, match="pair limit"):
        groebner_basis(
            [{(2, 0): 1, (0, 1): 1}, {(1, 1): 1, (0, 0): 1}],
            ["x", "y"], 7, max_pairs=0)


def test_deterministic_small_ideals_cross_check_against_sympy():
    sp = pytest.importorskip("sympy")
    import random
    rng = random.Random(2026)
    x, y = sp.symbols("x y")
    for seed in range(40):
        p = [3, 5, 7, 11][seed % 4]
        generators = []
        for _ in range(2 + rng.randrange(2)):
            poly = {}
            for _ in range(1 + rng.randrange(4)):
                poly[(rng.randrange(3), rng.randrange(3))] = rng.randrange(1, p)
            generators.append(poly)
        result = groebner_basis(generators, ["x", "y"], p)
        expressions = [sum(c * x**a * y**b for (a, b), c in g.items()) for g in generators]
        oracle = sp.groebner(expressions, x, y, modulus=p, order="lex")
        expected = {tuple((tuple(m), int(c) % p) for m, c in f.terms()) for f in oracle.polys}
        actual = set()
        for poly in result["basis"]:
            inv = pow(poly[0]["coefficient"], -1, p)
            actual.add(tuple((tuple(t["exponents"]), t["coefficient"] * inv % p) for t in poly))
        assert actual == expected, (seed, p, generators)


def test_cli_rejects_duplicate_sparse_exponents(tmp_path, capsys):
    import json
    from wengold.cli import main
    path = tmp_path / "ideal.json"
    path.write_text(json.dumps([[{"exponents": [1], "coefficient": 1},
                                 {"exponents": [1], "coefficient": 2}]]))
    assert main(["groebner", str(path), "--variables", "x", "--modulus", "5"]) == 2
    assert "duplicate exponent" in capsys.readouterr().out


def test_modulus_and_reduction_steps_are_bounded(monkeypatch):
    with pytest.raises(ValueError, match="safety cap"):
        groebner_basis([{(1,): 1}], ["x"], 1_000_003)
    monkeypatch.setattr("wengold.groebner.MAX_REDUCTION_STEPS", 3)
    with pytest.raises(ValueError, match="reduction step limit"):
        groebner_basis([{(1,): 1, (0,): 1}, {(100,): 1}], ["x"], 5)
