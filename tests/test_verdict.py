import json
from pathlib import Path

import pytest

from backend import models as db_models
from backend.scoring.verdict import Contender, decide
from backend.services import answers

ROWS = json.loads((Path(__file__).parent / "fixtures" / "math_answers_labelled.json").read_text())
SIZES = {
    "llama3.2:3b": 2.02, "mistral-nemo:latest": 7.07, "smollm2:360m": 0.73,
    "codellama:7b": 3.83, "functiongemma:latest": 0.30, "deepseek-coder:1.3b": 0.78,
}
NAMES = [*SIZES, "gpt-5.4-nano"]
LLAMA, NEMO, SMOL, CODELLAMA, GEMMA, DEEPSEEK, GPT = range(1, 8)
WALLET = next(r["item_id"] for r in ROWS if "wallet" in r["question"])


def field(*ids, change=None):
    """The labelled answers as contenders. `change` is {(model_id, item_id): result}."""
    out = []
    for model_id in ids:
        name = NAMES[model_id - 1]
        results = {r["item_id"]: "right" if r["right"] else "wrong" for r in ROWS if r["model"] == name}
        assert len(results) == 10
        for (m, item), result in (change or {}).items():
            if m == model_id:
                results[item] = result
        out.append(Contender(model_id, name, SIZES.get(name), 50.0, name not in SIZES, results))
    return out


ALL = range(1, 8)


def test_a_smaller_model_that_ties_is_picked():
    v = decide(field(*ALL))
    assert (v.kind, v.wording, v.pick, v.runner_up, v.split) == ("pick", "matches", LLAMA, NEMO, (1, 1))
    assert v.total == 10
    assert [v.scores[m] for m in (GPT, LLAMA, NEMO, SMOL, CODELLAMA, GEMMA, DEEPSEEK)] == [10, 9, 9, 3, 2, 1, 0]


def test_clear_winner():
    v = decide(field(NEMO, SMOL, CODELLAMA, GEMMA, DEEPSEEK, GPT))
    assert (v.kind, v.wording, v.pick) == ("pick", "clear", NEMO)
    v = decide(field(LLAMA, SMOL))
    assert (v.wording, v.split) == ("clear", (6, 0))
    assert v.p_value == pytest.approx(0.031, abs=0.001)


def test_only_one_local_model():
    v = decide(field(LLAMA, GPT))
    assert (v.kind, v.wording, v.pick, v.runner_up, v.split, v.p_value) == ("pick", "only", LLAMA, None, None, None)


def test_nothing_small_is_good_enough_names_one_that_is():
    v = decide(field(*ALL), max_gb=1)
    assert (v.kind, v.wording, v.pick, v.best, v.bigger) == ("none", "too_small", None, SMOL, LLAMA)


def test_nothing_fits_the_size_limit():
    v = decide(field(LLAMA, NEMO), max_gb=1)
    assert (v.kind, v.wording, v.best, v.bigger) == ("none", "too_small", None, LLAMA)


def test_a_limit_is_not_blamed_when_no_size_is_good_enough():
    v = decide(field(SMOL, CODELLAMA), max_gb=1)
    assert (v.wording, v.best, v.bigger) == ("below_bar", SMOL, None)


def test_a_model_of_unknown_size_is_not_said_to_fit():
    odd = Contender(9, "odd", None, 50.0, False, {1: "right"})
    assert decide([odd]).pick == 9
    assert decide([odd], max_gb=4).pick is None


def test_only_just_and_below_the_bar():
    small = field(SMOL, CODELLAMA, GEMMA, DEEPSEEK)
    v = decide(small, bar=0.3)
    assert (v.kind, v.wording, v.pick) == ("pick", "just", SMOL)
    v = decide(small, bar=0.7)
    assert (v.kind, v.wording, v.pick, v.best) == ("none", "below_bar", None, SMOL)


def test_exactly_on_the_bar_is_good_enough():
    results = {i: "right" if i < 7 else "wrong" for i in range(10)}
    assert decide([Contender(1, "m", 1.0, 1.0, False, results)], bar=0.7).pick == 1


def test_no_local_model_finished():
    assert decide(field(GPT)).wording == "unfinished"
    v = decide(field(*ALL, change={(m, WALLET): None for m in ALL}))
    assert (v.kind, v.wording, v.pick) == ("none", "unfinished", None)
    assert set(v.scores.values()) == {None}
    assert decide([]).wording == "unfinished"


def test_a_model_with_a_missing_answer_has_no_score():
    v = decide(field(LLAMA, NEMO, SMOL, change={(LLAMA, WALLET): None}))
    assert v.pick == NEMO and v.scores[LLAMA] is None


def test_an_absent_question_counts_as_no_answer():
    short = Contender(1, "short", 1.0, 1.0, False, {1: "right"})
    full = Contender(2, "full", 2.0, 1.0, False, {1: "right", 2: "right"})
    v = decide([short, full])
    assert v.pick == 2 and v.scores == {1: None, 2: 2}


def test_unclear_answer_that_could_change_the_pick_waits():
    v = decide(field(*ALL, change={(NEMO, WALLET): "unclear"}))
    assert (v.kind, v.wording, v.pick, v.needs_you) == ("waiting", "waiting", None, [(NEMO, WALLET)])


def test_unclear_answer_that_cannot_matter_does_not_wait():
    v = decide(field(*ALL, change={(DEEPSEEK, WALLET): "unclear"}))
    assert (v.kind, v.wording, v.pick, v.needs_you) == ("pick", "matches", LLAMA, [])


def test_you_are_only_asked_about_answers_that_matter():
    v = decide(field(*ALL, change={(NEMO, WALLET): "unclear", (DEEPSEEK, WALLET): "unclear", (GPT, WALLET): "unclear"}))
    assert v.needs_you == [(NEMO, WALLET)]


def test_unclear_answer_that_decides_the_bar_waits():
    results = {i: "right" for i in range(6)} | {6: "unclear", 7: "wrong", 8: "wrong", 9: "wrong"}
    v = decide([Contender(1, "m", 1.0, 1.0, False, results)], bar=0.7)
    assert (v.kind, v.needs_you) == ("waiting", [(1, 6)])


def test_unclear_is_not_counted_against_the_runner_up():
    a = Contender(1, "a", 1.0, 1.0, False, {i: "right" for i in range(10)})
    b = Contender(2, "b", 2.0, 1.0, False, {i: "right" if i < 4 else "unclear" for i in range(10)})
    v = decide([a, b])
    # b could still tie, and a would win that tie on size: the pick holds, "nothing came close" does not.
    assert v.pick == 1 and v.wording == "just" and v.split == (0, 0)


def test_equal_score_and_size_goes_to_the_faster():
    same = {1: "right"}
    v = decide([Contender(1, "slow", 1.0, 5.0, False, same), Contender(2, "fast", 1.0, 9.0, False, same)])
    assert v.pick == 2


def test_a_decision_still_missing_is_counted_per_model():
    v = decide(field(*ALL, change={(NEMO, WALLET): "unclear", (GPT, WALLET): "unclear"}))
    assert v.unclear == {NEMO: 1, GPT: 1}


@pytest.mark.parametrize("bar,total,count", [(0.7, 8, 6), (0.7, 10, 7), (1.0, 1, 1), (0.1, 30, 3)])
def test_bar_count(bar, total, count):
    full = dict.fromkeys(range(total), "right")
    short = {i: "right" if i < count - 1 else "wrong" for i in range(total)}
    enough = {i: "right" if i < count else "wrong" for i in range(total)}
    assert decide([Contender(1, "m", 1.0, 1.0, False, full)], bar).bar_count == count
    assert decide([Contender(1, "m", 1.0, 1.0, False, enough)], bar).kind == "pick"
    assert decide([Contender(1, "m", 1.0, 1.0, False, short)], bar).kind == "none"


# ── The route ─────────────────────────────────────────────

def test_route_gives_the_verdict(client, make_run):
    run, models, _ = make_run()
    body = client.get(f"/api/eval-runs/{run.id}/verdict").json()
    assert body["kind"] == "pick" and body["wording"] == "just"
    assert body["pick"] == models[0].id and body["runnerUp"] == models[1].id
    assert body["split"] == [1, 0] and body["pValue"] == 1.0 and body["needsYou"] == []
    assert body["scores"] == {str(models[0].id): 2, str(models[1].id): 1} and body["total"] == 2


def test_route_uses_the_saved_bar_and_the_size_limit(client, make_run):
    run, models, _ = make_run(results=(("right", "wrong"), ("right", "right")), bar=1.0)
    assert client.get(f"/api/eval-runs/{run.id}/verdict").json()["pick"] == models[1].id
    body = client.get(f"/api/eval-runs/{run.id}/verdict?max_gb=1.5").json()
    assert body["wording"] == "too_small" and body["bigger"] == models[1].id


def test_route_follows_your_correction(client, db, make_run):
    run, models, items = make_run(results=(("right", "right"), ("right", "right")))
    first = db.query(db_models.Answer).filter_by(run_id=run.id, model_id=models[0].id).first()
    answers.settle(db, first.id, "wrong")
    assert client.get(f"/api/eval-runs/{run.id}/verdict").json()["pick"] == models[1].id


@pytest.mark.parametrize("task", ["summarization", "chat", "translation"])
def test_route_gives_no_pick_for_tasks_without_right_and_wrong(client, make_run, task):
    run, _, _ = make_run(task=task)
    body = client.get(f"/api/eval-runs/{run.id}/verdict").json()
    assert (body["kind"], body["wording"], body["pick"]) == ("no_pick_task", "scores_only", None)


def test_route_gives_old_runs_no_pick(client, make_run):
    run, models, _ = make_run(evidence="rescored")
    body = client.get(f"/api/eval-runs/{run.id}/verdict").json()
    assert body["kind"] == "no_pick_task" and body["pick"] is None
    assert body["scores"][str(models[0].id)] == 2


@pytest.mark.parametrize("status,config", [
    ("running", {}), ("pending", {}), ("cancel_requested", {}), ("failed", {"progressPhase": "interrupted"})])
def test_route_gives_no_pick_until_the_run_has_ended(client, make_run, status, config):
    run, _, _ = make_run(status=status, **config)
    body = client.get(f"/api/eval-runs/{run.id}/verdict").json()
    assert body["wording"] == "unfinished" and body["pick"] is None


def test_route_leaves_out_a_model_that_stopped_early(client, make_run):
    run, models, _ = make_run(results=(("right", None), ("right", "right")))
    body = client.get(f"/api/eval-runs/{run.id}/verdict").json()
    assert body["pick"] == models[1].id and body["scores"][str(models[0].id)] is None


def test_an_unchecked_answer_leaves_the_model_without_a_score(client, make_run):
    run, models, _ = make_run(results=(("right", "unchecked"), ("right", "right")))
    assert client.get(f"/api/eval-runs/{run.id}/verdict").json()["scores"][str(models[0].id)] is None


def test_route_unknown_run(client):
    assert client.get("/api/eval-runs/999999/verdict").status_code == 404


def test_the_bar_is_saved_with_the_run(client, db, make_run):
    _, models, items = make_run()
    body = {"modelIds": [models[0].id], "taskType": "reasoning", "datasetId": items[0].dataset_id, "useJudge": False}
    assert client.post("/api/eval-runs", json=body).json()["configJson"]["bar"] == 0.7
    assert client.post("/api/eval-runs", json={**body, "bar": 0.9}).json()["configJson"]["bar"] == 0.9
    assert client.post("/api/eval-runs", json={**body, "bar": 1.5}).status_code == 422


def test_route_can_compare_only_some_of_the_models(client, make_run):
    run, models, _ = make_run(results=(("right", "right"), ("right", "wrong"), ("right", "wrong")), bar=0.5)
    ids = [models[1].id, models[2].id]
    body = client.get(f"/api/eval-runs/{run.id}/verdict", params={"model_ids": ids}).json()
    assert (body["pick"], body["runnerUp"], body["wording"]) == (*ids, "matches")
    assert set(body["scores"]) == {str(i) for i in ids} and body["total"] == 2


def test_route_says_how_many_are_needed_and_how_many_are_unclear(client, make_run):
    run, models, _ = make_run(results=(("right", "unclear"), ("right", "right")))
    body = client.get(f"/api/eval-runs/{run.id}/verdict").json()
    assert body["barCount"] == 2 and body["unclear"] == {str(models[0].id): 1}


def test_a_run_without_a_bar_has_no_bar_count(client, make_run):
    run, _, _ = make_run(evidence="rescored")
    assert client.get(f"/api/eval-runs/{run.id}/verdict").json()["barCount"] == 0
