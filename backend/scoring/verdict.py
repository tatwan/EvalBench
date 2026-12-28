"""
Turn right, wrong and unclear into a verdict: which local model to use, if any.

No database and no web here. The wording names a row of the verdict table in the
design; the page writes the sentence.
"""
from dataclasses import dataclass, field
from math import ceil, comb, inf
from typing import Literal

DEFAULT_BAR = 0.7       # share of the questions a model must get right
CHANCE = 0.05           # a lead less likely than this by luck is a clear one


@dataclass(frozen=True)
class Contender:
    model_id: int
    name: str
    size_gb: float | None
    tps: float | None
    cloud: bool
    results: dict[int, str | None]  # item_id -> right, wrong, unclear, or None for no answer


@dataclass(frozen=True)
class Verdict:
    kind: Literal["pick", "none", "waiting", "no_pick_task"]
    wording: Literal["matches", "just", "clear", "only", "too_small", "below_bar", "unfinished", "waiting", "scores_only"]
    pick: int | None = None
    runner_up: int | None = None
    best: int | None = None      # the top model within the size limit, picked or not
    bigger: int | None = None    # over the size limit, but clears the bar
    split: tuple[int, int] | None = None  # questions only the pick, or only the runner-up, got right
    p_value: float | None = None
    needs_you: list[tuple[int, int]] = field(default_factory=list)  # (model_id, item_id)
    scores: dict[int, int | None] = field(default_factory=dict)
    total: int = 0
    unclear: dict[int, int] = field(default_factory=dict)  # model_id -> how many are unclear, if any
    bar_count: int = 0           # right answers that clear the bar; 0 where there is no bar


def _score(model: Contender, unclear_is_right: bool = False) -> int:
    good = ("right", "unclear") if unclear_is_right else ("right",)
    return sum(r in good for r in model.results.values())


def _items(contenders: list[Contender]) -> list[int]:
    return sorted({item for c in contenders for item in c.results})


def _finished(model: Contender, items: list[int]) -> bool:
    return bool(items) and all(model.results.get(i) in ("right", "wrong", "unclear") for i in items)


def _rank(models: list[Contender], scores: dict[int, int]) -> list[Contender]:
    """Most right, then smaller, then faster."""
    return sorted(models, key=lambda m: (
        -scores[m.model_id], inf if m.size_gb is None else m.size_gb, -(m.tps or 0), m.model_id))


def _chance(split: tuple[int, int]) -> float:
    """Exact two-sided sign test: how often luck alone gives a split this uneven."""
    n = sum(split)
    if not n:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(min(split) + 1)) / 2 ** n)


def _picks_if_settled(models: list[Contender], clears) -> set[int | None]:
    """
    Every pick that settling the unclear answers could lead to. For each model it is
    enough to try the best case for it alone, and the worst case for it alone.
    """
    picks = set()
    for favoured in models:
        for lucky in (True, False):
            scores = {m.model_id: _score(m, (m is favoured) == lucky) for m in models}
            top = _rank(models, scores)[0]
            picks.add(top.model_id if clears(scores[top.model_id]) else None)
    return picks


def scores_only(contenders: list[Contender]) -> Verdict:
    """For tasks with no right or wrong, and for old runs: the scores, and no pick."""
    items = _items(contenders)
    scores = {c.model_id: _score(c) if _finished(c, items) else None for c in contenders}
    counts = {c.model_id: sum(r == "unclear" for r in c.results.values()) for c in contenders}
    unclear = {model_id: n for model_id, n in counts.items() if n}
    return Verdict("no_pick_task", "scores_only", scores=scores, total=len(items), unclear=unclear)


def decide(contenders: list[Contender], bar: float = DEFAULT_BAR, max_gb: float | None = None) -> Verdict:
    base = scores_only(contenders)
    scores, total = base.scores, base.total
    bar_count = ceil(bar * total - 1e-9)

    def clears(score: int) -> bool:
        return score >= bar_count

    def verdict(kind, wording, **rest) -> Verdict:
        return Verdict(kind, wording, scores=scores, total=total, unclear=base.unclear, bar_count=bar_count, **rest)

    local = [c for c in contenders if not c.cloud and scores[c.model_id] is not None]
    if not local:
        return verdict("none", "unfinished")

    fits = [c for c in local if max_gb is None or (c.size_gb is not None and c.size_gb <= max_gb)]
    if fits:
        picks = _picks_if_settled(fits, clears)
        if len(picks) > 1:
            needs_you = [(c.model_id, i) for c in fits if c.model_id in picks
                         for i, r in sorted(c.results.items()) if r == "unclear"]
            return verdict("waiting", "waiting", needs_you=needs_you)

    ranked = _rank(fits, scores)
    best = ranked[0] if ranked else None
    if best is None or not clears(scores[best.model_id]):
        bigger = next((c.model_id for c in _rank(local, scores) if clears(scores[c.model_id])), None)
        wording = "too_small" if bigger is not None or best is None else "below_bar"
        return verdict("none", wording, best=best.model_id if best else None, bigger=bigger)
    if len(ranked) == 1:
        return verdict("pick", "only", pick=best.model_id, best=best.model_id)

    second = ranked[1]
    # Only questions both have a firm result on: an unclear answer is not a loss.
    pairs = [(best.results[i], second.results[i]) for i in best.results]
    split = (pairs.count(("right", "wrong")), pairs.count(("wrong", "right")))
    p_value = _chance(split)
    if scores[best.model_id] == scores[second.model_id]:
        wording = "matches"
    else:
        wording = "clear" if p_value < CHANCE else "just"
    return verdict("pick", wording, pick=best.model_id, runner_up=second.model_id, best=best.model_id,
                   split=split, p_value=p_value)
