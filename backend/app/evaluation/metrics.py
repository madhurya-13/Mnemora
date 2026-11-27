"""Information-retrieval metrics used by the evaluation suites.

Pure functions with no dependencies so every number on the dashboard can be
recomputed independently in a test.
"""

from __future__ import annotations

import math
from typing import Iterable, Sequence


def precision_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    if k <= 0:
        return 0.0
    window = list(ranked[:k])
    if not window:
        return 0.0
    hits = sum(1 for item in window if item in set(relevant))
    return hits / len(window)


def recall_at_k(ranked: Sequence[str], relevant: Iterable[str], k: int) -> float:
    relevant_set = set(relevant)
    if not relevant_set:
        return 0.0
    hits = sum(1 for item in ranked[:k] if item in relevant_set)
    return hits / len(relevant_set)


def reciprocal_rank(ranked: Sequence[str], relevant: Iterable[str]) -> float:
    relevant_set = set(relevant)
    for index, item in enumerate(ranked, 1):
        if item in relevant_set:
            return 1.0 / index
    return 0.0


def dcg(gains: Sequence[float]) -> float:
    return sum(gain / math.log2(index + 1) for index, gain in enumerate(gains, 1))


def ndcg_at_k(ranked: Sequence[str], graded_relevance: dict[str, float], k: int) -> float:
    ideal = sorted(graded_relevance.values(), reverse=True)[:k]
    ideal_score = dcg(ideal)
    if ideal_score == 0:
        return 0.0
    observed = [graded_relevance.get(item, 0.0) for item in ranked[:k]]
    return dcg(observed) / ideal_score


def mean(values: Iterable[float]) -> float:
    items = list(values)
    return sum(items) / len(items) if items else 0.0


def f1(precision: float, recall: float) -> float:
    if precision + recall == 0:
        return 0.0
    return 2 * precision * recall / (precision + recall)


def set_precision_recall(predicted: Iterable[str], expected: Iterable[str]) -> tuple[float, float]:
    predicted_set, expected_set = set(predicted), set(expected)
    if not predicted_set and not expected_set:
        return 1.0, 1.0
    if not predicted_set:
        return 0.0, 0.0
    hits = len(predicted_set & expected_set)
    return hits / len(predicted_set), (hits / len(expected_set) if expected_set else 1.0)
