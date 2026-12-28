import pytest

from backend import models as m
from backend.services import answers

SETTINGS = {"temperature": 0, "seed": 1, "max_tokens": 2048, "thinking": False}


@pytest.fixture()
def db(own_db):
    return own_db


@pytest.fixture(autouse=True)
def ollama_off(monkeypatch):
    async def list_models():
        return None
    monkeypatch.setattr("backend.routers.eval_runs.list_models", list_models)


@pytest.fixture()
def two_runs(db, make_run):
    """Two runs on the same questions, one model each unless said otherwise."""
    def make(first=(("right", "right"),), second=(("right", "wrong"),), change=None, **config):
        base = {"settings": SETTINGS, "promptVersion": 2, **config}
        a, models_a, items = make_run(results=first, **base)
        dataset = db.get(m.GoldenDataset, items[0].dataset_id)
        b, models_b, _ = make_run(results=second, dataset=dataset, **{**base, **(change or {})})
        return a, models_a, b, models_b, items
    return make


def compare(client, a, model_a, b, model_b, **query):
    return client.get("/api/comparison", params={"a": f"{a.id}:{model_a.id}", "b": f"{b.id}:{model_b.id}", **query})


def test_same_run_two_models(client, make_run):
    run, (one, two, three), items = make_run(results=(("right", "right"), ("right", "wrong"), ("wrong", "failed")),
                                             settings=SETTINGS, promptVersion=2)
    found = compare(client, run, two, run, one)
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["verdict"]["pick"] == one.id and body["verdict"]["runnerUp"] == two.id
    assert [x["id"] for x in body["sheet"]["models"]] == [two.id, one.id]
    assert {c["modelId"] for c in body["sheet"]["cells"]} == {one.id, two.id} and len(body["sheet"]["cells"]) == 4
    assert body["sheet"]["sizeLimits"] == [1] and body["sheet"]["problems"] == []


def test_two_runs_same_questions(client, db, two_runs):
    a, (one,), b, (two,), items = two_runs(bar=0.5, change={"bar": 1.0})
    for run, value in ((a, 0.8), (b, 0.6)):
        answer = db.query(m.Answer).filter_by(run_id=run.id).first()
        answers.add_check(db, answer.id, "llm_correctness", "judge", "unchecked", score=value)
    body = compare(client, a, one, b, two).json()
    assert body["sheet"]["runId"] == a.id and [x["id"] for x in body["sheet"]["items"]] == [i.id for i in items]
    assert [(c["modelId"], c["result"]) for c in body["sheet"]["cells"]] == [
        (one.id, "right"), (one.id, "right"), (two.id, "right"), (two.id, "wrong")]
    assert [x["runId"] for x in body["sheet"]["models"]] == [a.id, b.id]  # where each one's answers are
    assert body["sheet"]["measures"][0]["values"] == {str(one.id): 0.8, str(two.id): 0.6}
    assert body["verdict"]["barCount"] == 1 and body["verdict"]["pick"] == one.id  # the bar of run a
    assert compare(client, b, two, a, one).json()["verdict"]["barCount"] == 2


def test_the_size_limit_works_for_a_pair(client, two_runs):
    a, models, b, (two,), _ = two_runs(first=(("wrong", "wrong"), ("right", "right")), second=(("right", "wrong"),), bar=1.0)
    body = compare(client, a, models[1], b, two, max_gb=1).json()
    assert body["verdict"]["wording"] == "too_small" and body["verdict"]["bigger"] == models[1].id


@pytest.mark.parametrize("change,why", [
    ({"settings": {**SETTINGS, "seed": 7, "max_tokens": 100}}, "different settings: seed, max_tokens"),
    ({"promptVersion": 1}, "asked differently")])
def test_different_settings_are_refused_with_the_reason(client, two_runs, change, why):
    a, (one,), b, (two,), _ = two_runs(change=change)
    refused = compare(client, a, one, b, two)
    assert refused.status_code == 409 and why in refused.json()["detail"]


def test_different_questions_are_refused(client, make_run):
    a, (one, _), _ = make_run(settings=SETTINGS, promptVersion=2)
    b, (two, _), _ = make_run(settings=SETTINGS, promptVersion=2)
    refused = compare(client, a, one, b, two)
    assert refused.status_code == 409 and "different questions" in refused.json()["detail"]


def test_the_same_questions_for_another_task_are_refused(client, db, two_runs, make_run):
    a, (one,), b, (two,), _ = two_runs(change={"task": "qa"})
    refused = compare(client, a, one, b, two)
    assert refused.status_code == 409 and "different tasks" in refused.json()["detail"]


@pytest.mark.parametrize("evidence", ["rescored", "kept", "invalid"])
def test_old_runs_are_refused(client, two_runs, evidence):
    a, (one,), b, (two,), _ = two_runs(change={"evidence": evidence})
    for pair in ((a, one, b, two), (b, two, a, one)):
        refused = compare(client, *pair)
        assert refused.status_code == 409 and "old run" in refused.json()["detail"]


@pytest.mark.parametrize("change,why", [({"status": "running"}, "still going"), ({"progressPhase": "interrupted"}, "interrupted")])
def test_a_run_without_a_verdict_is_refused(client, two_runs, change, why):
    a, (one,), b, (two,), _ = two_runs(change=change)
    refused = compare(client, a, one, b, two)
    assert refused.status_code == 409 and why in refused.json()["detail"]


def test_the_same_model_twice_and_unknown_ones(client, two_runs):
    a, (one,), b, (two,), _ = two_runs()
    same = compare(client, a, one, a, one)
    assert same.status_code == 409 and "two different models" in same.json()["detail"]
    assert compare(client, a, two, b, two).status_code == 404
    assert client.get("/api/comparison", params={"a": "999:1", "b": "999:2"}).status_code == 404
    assert client.get("/api/comparison", params={"a": "x", "b": "1:2"}).status_code == 422
