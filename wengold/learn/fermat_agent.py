"""Autoformalization exercise: retrieve a reviewed FIFO SVA template.

The small, fixed vocabulary and conservative abstention rules are intentional.
A human must still check that the property matches the sentence and the DUT.
"""
from __future__ import annotations

from collections import Counter
from math import log, sqrt
import re

DEFAULT = "Reject a write when the FIFO is full and there is no read."

# (trigger for coverage, assertion, training phrases, held-out paraphrases)
INTENTS = {
    "exclusive": (
        "full || empty", "!(full && empty)",
        ("Full and empty are mutually exclusive",
         "The FIFO cannot be full and empty together",
         "Full and empty must never both be high"),
        ("Never assert full and empty together", "Empty and full are mutually exclusive")),
    "overflow": (
        "full && wr_en && !rd_en", "full && wr_en && !rd_en |=> full",
        ("Reject a write to a full FIFO without a read",
         "When full a write alone keeps the FIFO full",
         "Ignore a push if full and there is no pop"),
        (DEFAULT, "Stay full after a push without a pop")),
    "underflow": (
        "empty && rd_en && !wr_en", "empty && rd_en && !wr_en |=> empty",
        ("Reject a read from an empty FIFO without a write",
         "When empty a read alone keeps the FIFO empty",
         "Ignore a pop if empty and there is no push"),
        ("Reject a read when empty and there is no write",
         "Stay empty after a pop without a push")),
    "full_both": (
        "full && rd_en && wr_en", "full && rd_en && wr_en |=> !full",
        ("Simultaneous read and write at full clears full",
         "When full accept only the read if both enables are high",
         "Push and pop together when full must clear full"),
        ("Clear full after a simultaneous write and read at full",
         "When full both enables should clear full")),
    "empty_both": (
        "empty && rd_en && wr_en", "empty && rd_en && wr_en |=> !empty",
        ("Simultaneous read and write at empty clears empty",
         "When empty accept only the write if both enables are high",
         "Push and pop together when empty must clear empty"),
        ("Clear empty after a simultaneous write and read at empty",
         "When empty both enables should clear empty")),
}


def _features(text):
    words = re.findall(r"[a-z]+", text.lower())
    return Counter(words + [" ".join(pair) for pair in zip(words, words[1:])])


_TRAIN = [(name, _features(text)) for name, (_, _, phrases, _) in INTENTS.items()
          for text in phrases]
_DF = Counter(token for _, tokens in _TRAIN for token in tokens)
_IDF = {t: 1 + log((1 + len(_TRAIN)) / (1 + n)) for t, n in _DF.items()}


def _vector(counts):
    vec = {t: n * _IDF[t] for t, n in counts.items() if t in _IDF}
    norm = sqrt(sum(x*x for x in vec.values())) or 1.0
    return {t: x / norm for t, x in vec.items()}


_INDEX = [(name, _vector(counts)) for name, counts in _TRAIN]


def _supported(text, counts, name):
    # An ambiguous or reversed request should not silently select a template.
    if re.search(r"[^a-zA-Z .,\t]", text):
        return False
    if any(t not in _DF and t not in {"stay", "after", "should", "assert", "is"}
           for t in counts if " " not in t):
        return False
    if name == "exclusive":
        return ("full" in counts and "empty" in counts and
                any(t in counts for t in ("never", "cannot", "mutually exclusive")) and
                not {"push", "pop", "write", "read", "without", "no"}.intersection(counts))
    if ("full" in counts) == ("empty" in counts) or {"never", "cannot"}.intersection(counts):
        return False
    full = "full" in counts
    if full != (name in {"overflow", "full_both"}):
        return False
    if name.endswith("_both"):
        return (not {"no", "without", "alone", "reject", "ignore", "keeps", "stay"}.intersection(counts)
                and ("both enables" in counts or
                     (("simultaneous" in counts or "together" in counts)
                      and {"read", "pop"}.intersection(counts)
                      and {"write", "push"}.intersection(counts)))
                and ("clear" in counts or "clears" in counts
                     or ("only the read" if full else "only the write") in text.lower()))
    request, other = (("write", "push"), ("read", "pop")) if full else (("read", "pop"), ("write", "push"))
    absent = any(f"no {t}" in counts or f"without a {t}" in text.lower()
                 or f"without {t}" in counts for t in other)
    return (any(t in counts for t in request) and not
            {"clear", "clears", "both", "simultaneous", "together", "accept"}.intersection(counts)
            and (absent or ("alone" in counts and not set(other).intersection(counts))))


def classify(text):
    counts = _features(text)
    query = _vector(counts)
    scores = dict.fromkeys(INTENTS, 0.0)
    for name, doc in _INDEX:
        scores[name] = max(scores[name], sum(w * doc.get(t, 0) for t, w in query.items()))
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    margin = scores[first] - scores[second]
    ok = scores[first] >= 0.30 and margin >= 0.035 and _supported(text, counts, first)
    return (first if ok else None), scores[first], margin


def template(name):
    trigger, expr, _, _ = INTENTS[name]
    clock = "@(posedge clk) disable iff (!rst_n)"
    return (f"a_ml_{name}: assert property ({clock}\n    {expr});\n"
            f"c_ml_{name}: cover property ({clock}\n    {trigger});")


def run(requirement=DEFAULT):
    if not isinstance(requirement, str) or not requirement.strip() or len(requirement) > 240:
        raise ValueError("supply one FIFO requirement of 1 to 240 characters")
    name, score, margin = classify(requirement)
    test = [(k, classify(s)[0]) for k, (_, _, _, phrases) in INTENTS.items() for s in phrases]
    correct = sum(k == predicted for k, predicted in test)
    return {
        "agent": "Fermat · FIFO assertion drafting", "requirement": requirement,
        "intent": name, "similarity": score, "margin": margin,
        "status": "review" if name else "abstain", "sva": template(name) if name else None,
        "train_size": len(_TRAIN), "test_size": len(test), "correct": correct,
        "abstentions": sum(p is None for _, p in test),
        "majority_correct": max(Counter(k for k, _ in test).values()),
        "summary": ((f"Review candidate     {name}" if name else "No supported match") +
                    f"     Similarity {score:.2f}     Holdout {correct}/{len(test)}"),
        "scope": ("Five flag checks for the demo FIFO. Review timing and intent before use. "
                  "The cover checks for stimulus. Neither output proves data integrity."),
    }
