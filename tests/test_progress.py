import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from backend import models as m
from backend.database import get_db
from backend.main import app
from backend.services import eval_runner, progress
from tests.test_eval_runner import World, solve, world  # noqa: F401  (world is a fixture)

pytestmark = pytest.mark.asyncio


async def collect(run_id, seen, ended=lambda: None):
    async for event in progress.watch(run_id, ended):
        seen.append(event)


async def watching(run_id, *lists):
    """Start one watcher per list, and wait until each is there."""
    tasks = [asyncio.create_task(collect(run_id, seen)) for seen in lists]
    while not all(lists):
        await asyncio.sleep(0)
    return tasks


async def test_two_watchers_get_every_event(world):
    world.answers_with(solve)
    run_id = world.run()
    first, second = [], []
    tasks = await watching(run_id, first, second)
    await eval_runner.run_eval(run_id)
    await asyncio.wait_for(asyncio.gather(*tasks), 2)
    assert first == second and first[0] == {"type": "watching"}
    assert [e["completed"] for e in first if e.get("result")] == [1, 2, 3, 4]
    assert first[-1]["type"] == "done" and first[-1]["status"] == "completed"
    assert progress._watchers == {}


async def test_watching_an_ended_run_says_done_at_once():
    seen = []
    await asyncio.wait_for(collect(1, seen, ended=lambda: "completed"), 1)
    assert seen == [{"type": "watching"}, {"type": "done", "status": "completed", "done": True}]


async def test_a_run_that_ends_while_you_connect_is_not_missed():
    """It ends after the first event and before the watcher waits: the news must already be on its way."""
    stream = progress.watch(1, lambda: None)
    assert (await anext(stream))["type"] == "watching"
    progress.publish(1, {"type": "done", "done": True})
    assert (await asyncio.wait_for(anext(stream), 1))["type"] == "done"


async def test_watcher_leaving_does_not_stop_the_run(world):
    world.answers_with(lambda *_: slow())
    run_id = world.run()
    leaves, stays = [], []
    leaving, staying = await watching(run_id, leaves, stays)
    task = asyncio.create_task(eval_runner.run_eval(run_id))
    while len(leaves) < 5:
        await asyncio.sleep(0.001)
    leaving.cancel()
    await asyncio.wait_for(asyncio.gather(task, staying), 5)
    assert world.status().status == "completed" and len(world.asked) == 4
    assert [e["completed"] for e in stays if e.get("result")] == [1, 2, 3, 4]


async def slow():
    await asyncio.sleep(0.005)
    return "4"


async def test_a_watcher_far_behind_is_dropped_and_others_are_not(monkeypatch):
    monkeypatch.setattr(progress, "MOST_BEHIND", 3)
    behind, keeps_up = progress.watch(1, lambda: None), progress.watch(1, lambda: None)
    await anext(behind), await anext(keeps_up)
    for n in range(5):
        progress.publish(1, {"n": n})
        assert (await anext(keeps_up)) == {"n": n}
    with pytest.raises(StopAsyncIteration):  # the connection closes, and the browser comes back
        await anext(behind)
    await keeps_up.aclose()
    assert progress._watchers == {}


async def test_progress_waits_as_long_as_the_run_is_going(monkeypatch):
    """One long answer can take more than five minutes."""
    monkeypatch.setattr(progress, "KEEPALIVE_S", 0.001)
    status = None
    stream = progress.watch(1, lambda: status)
    assert (await anext(stream))["type"] == "watching"
    assert {(await anext(stream))["type"] for _ in range(20)} == {"keepalive"}
    status = "failed"  # it ended without saying so
    assert (await anext(stream)) == {"type": "done", "status": "failed", "done": True}


async def test_the_route_streams_and_ends(world):
    world.answers_with(solve)
    run_id = world.run()
    await eval_runner.run_eval(run_id)
    app.dependency_overrides[get_db] = lambda: world.db
    try:
        text = TestClient(app).get(f"/api/eval-runs/{run_id}/progress").text
        assert TestClient(app).get("/api/eval-runs/999/progress").status_code == 404
    finally:
        app.dependency_overrides.clear()
    assert [json.loads(line[6:])["type"] for line in text.split("\n\n") if line] == ["watching", "done"]


# ── Try it again ──────────────────────────────────────────

@pytest.fixture()
def client(world, monkeypatch):
    """The routes on the runner's database. A retry is noted, and run by the test."""
    started = []

    async def note(run_id, only_missing=False):
        started.append((run_id, only_missing))

    async def list_models():
        return world.ollama

    world.ollama = [{"name": n, "digest": "d1"} for n in ("a", "b")]
    monkeypatch.setattr("backend.routers.eval_runs.run_eval", note)
    monkeypatch.setattr("backend.routers.eval_runs.list_models", list_models)
    app.dependency_overrides[get_db] = lambda: world.db
    with TestClient(app) as c:
        c.started = started
        yield c
    app.dependency_overrides.clear()


def retry(client, world):
    world.db.expire_all()
    return client.post(f"/api/eval-runs/{world.run_id}/retry")


def fails_once(world, *whom):
    """These (model, part of the question) pairs crash the first time."""
    from tests.test_eval_runner import said
    left = set(whom)

    def reply(model, prompt, settings):
        for pair in list(left):
            if pair[0] == model and pair[1] in prompt:
                left.discard(pair)
                return said("", status="failed", error="it crashed")
        return solve(model, prompt)
    world.answers_with(reply)


async def test_retry_asks_only_what_is_missing(client, world):
    fails_once(world, ("a", "2+2"))
    await eval_runner.run_eval(world.run())
    when = world.status().timestamp
    a, b = world.models
    assert world.verdict().scores == {a.id: None, b.id: 2}
    response = retry(client, world)
    assert response.status_code == 200 and response.json()["status"] == "pending"
    for _ in range(200):  # it starts in the background, on the app's own loop
        if client.started:
            break
        await asyncio.sleep(0.005)
    assert client.started == [(world.run_id, True)]
    world.asked.clear()
    await eval_runner.run_eval(world.run_id, only_missing=True)
    assert [(name, "2+2" in prompt) for name, prompt in world.asked] == [("a", True)]
    assert world.verdict().scores == {a.id: 2, b.id: 2}
    assert world.db.query(m.Answer).count() == 4 and world.db.query(m.Answer).filter_by(status="failed").count() == 0
    run = world.status()
    config = run.config_json
    assert run.status == "completed" and run.timestamp == when
    assert (config["completedPairs"], config["totalPairs"], config["errorCount"], config["errors"]) == (4, 4, 0, [])


async def test_retry_after_stop_finishes_the_run(client, world):
    def reply(model, prompt, _):
        if len(world.asked) == 3:
            world.db.get(m.EvalRun, world.run_id).status = "cancel_requested"
            world.db.commit()
        return solve(model, prompt)

    world.answers_with(reply)
    await eval_runner.run_eval(world.run())
    assert world.status().status == "cancelled"
    first_duration = world.status().config_json["durationSeconds"]
    assert retry(client, world).status_code == 200
    seen = []
    tasks = await watching(world.run_id, seen)
    await eval_runner.run_eval(world.run_id, only_missing=True)
    await asyncio.wait_for(asyncio.gather(*tasks), 2)
    assert len(world.asked) == 4 and world.status().status == "completed"
    assert [(e["completed"], e["total"]) for e in seen if e.get("result")] == [(4, 4)]
    config = world.status().config_json
    assert config["progressPhase"] == "finished" and config["cancelRequested"] is False
    assert config["durationSeconds"] >= first_duration
    assert world.verdict().kind == "pick"


async def test_retry_after_the_app_closed(client, world):
    from backend.main import mark_interrupted_runs
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    last = world.db.query(m.Answer).order_by(m.Answer.id.desc()).first()
    world.db.query(m.CheckRow).filter_by(answer_id=last.id).delete()  # it closed between the answer and its check
    world.db.get(m.EvalRun, world.run_id).status = "running"
    world.db.commit()
    mark_interrupted_runs(world.db)
    world.asked.clear()
    assert retry(client, world).status_code == 200
    await eval_runner.run_eval(world.run_id, only_missing=True)
    assert len(world.asked) == 1 and world.verdict().kind == "pick"


async def test_retry_uses_the_settings_of_the_run(client, world):
    seen = []
    fails_once(world, ("a", "2+2"))
    await eval_runner.run_eval(world.run(models=("a",)))
    run = world.db.get(m.EvalRun, world.run_id)
    run.config_json = {**run.config_json, "settings": {"temperature": 0, "seed": 9, "max_tokens": 100, "thinking": False}}
    world.db.commit()
    world.answers_with(lambda model, prompt, settings: seen.append(settings) or "4")
    assert retry(client, world).status_code == 200
    await eval_runner.run_eval(world.run_id, only_missing=True)
    assert [(s.seed, s.max_tokens) for s in seen] == [(9, 100)]
    assert world.status().config_json["settings"]["seed"] == 9


async def test_retry_refused_when_model_changed(client, world):
    fails_once(world, ("b", "3+3"))
    await eval_runner.run_eval(world.run())
    world.ollama = [{"name": "a", "digest": "other"}, {"name": "b", "digest": "newer"}]
    refused = retry(client, world)
    # a has every answer, so its new version does not matter.
    assert refused.status_code == 409 and "b has been updated" in refused.json()["detail"]
    assert client.started == [] and world.status().status == "completed"
    assert world.db.query(m.Answer).count() == 4


async def test_retry_needs_ollama(client, world):
    fails_once(world, ("b", "3+3"))
    await eval_runner.run_eval(world.run())
    world.ollama = None
    refused = retry(client, world)
    assert refused.status_code == 409 and "Ollama is not running" in refused.json()["detail"]


@pytest.mark.parametrize("change,why", [
    ({"evidence": "rescored"}, "old run"), ({"evidence": "invalid"}, "old run"), ({"promptVersion": 1}, "asked differently")])
async def test_retry_refused_for_old_runs(client, world, change, why):
    fails_once(world, ("b", "3+3"))
    await eval_runner.run_eval(world.run())
    run = world.db.get(m.EvalRun, world.run_id)
    run.config_json = {**run.config_json, **change}
    world.db.commit()
    refused = retry(client, world)
    assert refused.status_code == 409 and why in refused.json()["detail"] and client.started == []


async def test_retry_refused_when_there_is_nothing_to_do(client, world):
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    refused = retry(client, world)
    assert refused.status_code == 409 and "every answer" in refused.json()["detail"]
    world.db.get(m.EvalRun, world.run_id).status = "running"
    world.db.commit()
    refused = retry(client, world)
    assert refused.status_code == 409 and "still going" in refused.json()["detail"]
    assert client.post("/api/eval-runs/999/retry").status_code == 404


async def test_retry_of_summaries_knows_what_is_missing(client, world):
    world.answers_with(lambda model, *_: "Short")
    await eval_runner.run_eval(world.run("translation", [("One", "Un"), ("Two", "Deux")], models=("a",)))
    assert retry(client, world).status_code == 409


async def test_a_run_that_never_started_can_be_tried_again(client, world):
    world.monkeypatch.setattr(eval_runner, "_load_items", lambda *_: 1 / 0)
    await eval_runner.run_eval(world.run())
    assert world.status().status == "failed"
    assert retry(client, world).status_code == 200


async def test_settled_answers_survive_a_retry(client, world):
    from backend.services import answers
    fails_once(world, ("a", "2+2"))
    await eval_runner.run_eval(world.run())
    kept = world.db.query(m.Answer).filter_by(model_id=world.models[1].id).first()
    answers.settle(world.db, kept.id, "wrong")
    assert retry(client, world).status_code == 200
    await eval_runner.run_eval(world.run_id, only_missing=True)
    assert answers.decision(world.db, kept.id).decided_by == "you"
    a, b = world.models
    assert world.verdict().scores == {a.id: 2, b.id: 1}


async def test_a_retry_does_not_mix_two_judges(client, world):
    from backend.scoring.llm_judge import JudgeScore
    fails_once(world, ("a", "2+2"))
    world.judged_by(lambda *_, **__: JudgeScore(0.5, "ok"))
    await eval_runner.run_eval(world.run(models=("a",), judgeModel="another"))
    assert len(world.scores("llm_correctness")) == 1
    assert retry(client, world).status_code == 200
    await eval_runner.run_eval(world.run_id, only_missing=True)
    assert len(world.scores("llm_correctness")) == 1
