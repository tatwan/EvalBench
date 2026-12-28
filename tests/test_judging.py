"""The judge: tested before a run, stopped when it cannot work, and asked again about saved answers. No company is called."""
import time
from types import SimpleNamespace

import pytest

from backend import models as m
from backend.scoring import llm_judge
from backend.scoring.llm_judge import JudgeScore
from backend.services import eval_runner, judging, providers
from tests.test_eval_runner import MATH, solve, world  # noqa: F401

REFUSED = providers.explain("openai", 401, {"error": {"message": "Incorrect API key provided: sk-invented-1234567890"}})
DOWN = providers.explain("openai", None)


class Judge:
    """An OpenAI-style client. `replies` are given in turn, the last one for ever."""
    company = "openai"

    def __init__(self, *replies):
        self.replies, self.prompts = list(replies), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **sent):
        self.prompts.append(sent["messages"][-1]["content"])
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=reply), finish_reason="stop")])


class Failed(Exception):
    def __init__(self, status, message, **body):
        super().__init__(f"Error code: {status} - {message}")
        self.status_code, self.body = status, {"message": message, **body}


GOOD, WRONG_KEY = "Justification: Clear.\nScore: 4", Failed(401, "Incorrect API key provided: sk-invented-1234567890")


def sheet(world, run_id=None):
    from backend.services import run_sheet
    world.db.expire_all()
    return run_sheet.sheet(world.db, world.db.get(m.EvalRun, run_id or world.run_id), None)


def item(world):
    from backend.services import run_sheet
    world.db.expire_all()
    return run_sheet.item_answers(world.db, world.db.get(m.EvalRun, world.run_id), world.items[0].id)


@pytest.fixture()
def cloud_judge(world, monkeypatch):  # noqa: F811
    """A judge at OpenAI, with an invented key, whose replies a test chooses."""
    world.db.add_all([m.Setting(key="judge_model", value="openai::writer"), m.Setting(key="openai_api_key", value="invented")])
    world.db.commit()
    def replies(*wanted):
        judge = Judge(*wanted)
        monkeypatch.setattr(llm_judge, "get_model_client", lambda db, ref: (judge, "writer", None, None))
        return judge
    return replies


# ── During a run ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_after_a_refused_key_the_judge_is_not_asked_again(world, cloud_judge):  # noqa: F811
    judge = cloud_judge(WRONG_KEY)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    assert len(judge.prompts) == 1 and world.status().status == "completed"
    found = sheet(world).judge
    assert (found.state, found.scored, found.total) == ("none", 0, 4)
    assert "OpenAI refused this key" in found.problem and "invented-123" not in found.problem
    assert providers.known(world.db, "openai").state == "refused"
    assert not [c for c in world.scores("llm_correctness") if c is not None]


@pytest.mark.asyncio
async def test_a_company_that_is_away_is_given_up_after_three(world, cloud_judge):  # noqa: F811
    judge = cloud_judge(Failed(503, "down"))
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    assert len(judge.prompts) == 3
    assert "problem of its own" in sheet(world).judge.problem


@pytest.mark.asyncio
async def test_one_failure_in_between_does_not_stop_it(world, cloud_judge):  # noqa: F811
    judge = cloud_judge(GOOD, Failed(503, "down"), GOOD)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    found = sheet(world).judge
    assert len(judge.prompts) == 4 and (found.state, found.scored, found.requests) == ("partly", 3, 1) and found.problem


@pytest.mark.asyncio
async def test_scores_and_reasons_can_be_read(world, cloud_judge):  # noqa: F811
    cloud_judge("Justification: It keeps to the text.\nScore: 4")
    world.answers_with(lambda *_: "Short.")
    await eval_runner.run_eval(world.run("summarization", [("A long article", "Short")], models=("a",)))
    found = sheet(world)
    assert (found.judge.state, found.judge.model, found.judge.problem) == ("done", "writer", None)
    assert [x.key for x in found.judge.measures] == ["llm_faithfulness", "llm_coherence", "llm_relevance"]
    assert set(found.judge.measures[0].values.values()) == {0.75}
    assert not [x for x in found.measures if x.key.startswith("llm_")]
    said = item(world).answers[0].judged
    assert [(x.score, x.reason) for x in said] == [(4, "It keeps to the text.")] * 3 and said[0].label


@pytest.mark.asyncio
async def test_a_judge_that_works_clears_no_credit(world, cloud_judge):  # noqa: F811
    providers.remember(world.db, "openai", providers.explain("openai", 402))
    cloud_judge(GOOD)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(models=("a",)))
    assert providers.known(world.db, "openai").state == "works"


# ── Saved answers ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_saved_answers_are_judged_without_asking_the_models(world, cloud_judge):  # noqa: F811
    cloud_judge(WRONG_KEY)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    asked = len(world.asked)
    judge = cloud_judge(GOOD)
    providers.remember(world.db, "openai", None)
    assert judging.why_not(world.db, world.status()) is None
    await judging.judge_saved(world.run_id)
    found = sheet(world).judge
    assert (found.state, found.scored, found.requests, found.problem) == ("done", 4, 0, None)
    assert len(world.asked) == asked and len(judge.prompts) == 4
    assert [c for c in world.scores("llm_correctness")] == [0.75] * 4  # what failed before is gone
    assert judging.why_not(world.db, world.status()) == "Every answer has its scores already."


@pytest.mark.asyncio
async def test_only_what_is_missing_is_asked_and_kept_when_it_stops(world, cloud_judge):  # noqa: F811
    cloud_judge(GOOD, WRONG_KEY)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    assert sheet(world).judge.scored == 1
    judge = cloud_judge(GOOD, WRONG_KEY)
    providers.remember(world.db, "openai", None)
    await judging.judge_saved(world.run_id)
    assert len(judge.prompts) == 2 and (sheet(world).judge.scored, sheet(world).judge.state) == (2, "partly")


@pytest.mark.asyncio
async def test_a_run_without_a_judge_can_be_judged_later(world, cloud_judge):  # noqa: F811
    cloud_judge(GOOD)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(models=("a",), useJudge=False))
    before = sheet(world).judge
    assert (before.state, before.problem, before.requests, before.now) == ("none", None, 2, "writer")
    await judging.judge_saved(world.run_id)
    assert sheet(world).judge.state == "done" and world.status().config_json["judgeModel"] == "openai::writer"


@pytest.mark.asyncio
async def test_two_judges_are_never_mixed(world, cloud_judge):  # noqa: F811
    cloud_judge(GOOD, WRONG_KEY)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(judgeModel="openai::writer"))
    world.db.get(m.Setting, "judge_model").value = "openai::other"
    world.db.commit()
    providers.remember(world.db, "openai", None)
    assert "scored by writer" in judging.why_not(world.db, world.status())


@pytest.mark.asyncio
async def test_it_can_be_stopped_and_ends_when_the_run_is_deleted(world, cloud_judge):  # noqa: F811
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(useJudge=False))
    judge = cloud_judge(GOOD)
    create = judge.create
    def then(change):
        def inner(**sent):
            change()
            return create(**sent)
        return SimpleNamespace(completions=SimpleNamespace(create=inner))
    judge.chat = then(lambda: judging.stop(world.run_id))
    await judging.judge_saved(world.run_id)
    assert len(judge.prompts) == 1 and sheet(world).judge.scored == 1

    def delete():
        world.db.query(m.EvalRun).delete()
        world.db.commit()
    judge.chat = then(delete)
    checks = world.db.query(m.CheckRow).count()
    await judging.judge_saved(world.run_id)
    assert len(judge.prompts) == 2 and world.db.query(m.CheckRow).count() == checks


def old_failure(db, make_run):
    from backend.services import answers
    run, _, _ = make_run(judgeModel="gpt-5.4", useJudge=True)
    for a in db.query(m.Answer).filter_by(run_id=run.id):
        answers.add_check(db, a.id, "llm_correctness", "judge", "unchecked", reason=(
            "Judge API Error: Error code: 401 - {'error': {'message': 'Incorrect API key provided: sk-inven*****7890.', 'code': 'invalid_api_key'}}"))
    return run


def test_a_run_from_version_2_0_says_why(client, db, make_run):
    run = old_failure(db, make_run)
    judge = client.get(f"/api/eval-runs/{run.id}/sheet").json()["judge"]
    assert judge["state"] == "none" and judge["model"] == "gpt-5.4" and judge["problem"].startswith("OpenAI refused this key")
    assert "sk-inven" not in str(judge)


# ── The test and the start of a run ───────────────────────

@pytest.fixture()
def start(client, db, monkeypatch):
    async def run_eval(*_, **__):
        return None
    async def list_models():
        return [{"name": "local:1b", "capabilities": ["completion"]}]
    monkeypatch.setattr("backend.routers.eval_runs.run_eval", run_eval)
    monkeypatch.setattr("backend.routers.eval_runs.list_models", list_models)
    db.query(m.Setting).delete()
    db.add_all([m.Setting(key="judge_model", value="openai::writer"), m.Setting(key="openai_api_key", value="invented")])
    model = db.query(m.Model).filter_by(name="local:1b").first() or m.Model(name="local:1b")
    data = m.GoldenDataset(name="Judged sums", source="manual", task="reasoning")
    db.add_all([model, data])
    db.flush()
    db.add(m.GoldenItem(dataset_id=data.id, input="Q", expected_output="1"))
    db.commit()
    yield lambda **more: client.post("/api/eval-runs", json={"taskType": "reasoning", "datasetId": data.id, "modelIds": [model.id], **more})
    db.query(m.Setting).delete()
    db.commit()


def judge_is(monkeypatch, *replies):
    judge = Judge(*replies)
    monkeypatch.setattr(llm_judge, "get_model_client", lambda db, ref: (judge, "writer", None, None))
    return judge


def test_a_run_does_not_start_with_a_judge_that_fails(client, db, start, monkeypatch):
    before = db.query(m.EvalRun).count()
    judge = judge_is(monkeypatch, WRONG_KEY)
    refused = start()
    assert refused.status_code == 409 and refused.json()["detail"].startswith("The judge cannot score now. OpenAI refused this key")
    assert len(judge.prompts) == 1 and db.query(m.EvalRun).count() == before
    assert start(useJudge=False).status_code == 201 and len(judge.prompts) == 1  # not asked, nothing paid


def test_a_judge_that_works_is_asked_once_before_the_start(start, monkeypatch):
    judge = judge_is(monkeypatch, GOOD)
    assert start().status_code == 201 and len(judge.prompts) == 1


def test_the_test_of_the_judge_shows_its_score_and_reason(client, start, monkeypatch):
    ask = lambda: client.post("/api/settings/test-connection", json={"target": "judge"}).json()  # noqa: E731
    judge_is(monkeypatch, "Justification: Natural and correct.\nScore: 5")
    said = ask()
    assert (said["ok"], said["score"], said["reason"]) == (True, 5, "Natural and correct.") and said["sample"]
    judge_is(monkeypatch, Failed(404, "The model does not exist", code="model_not_found"))
    said = ask()
    assert said["ok"] is False and "no such model" in said["message"] and said["score"] is None
    judge_is(monkeypatch, "I like it")
    assert "no score that could be read" in ask()["message"]


def test_judging_again_over_the_page(client, db, make_run, start, monkeypatch):
    started = []
    async def judge_saved(run_id):
        started.append(run_id)
    monkeypatch.setattr(judging, "judge_saved", judge_saved)
    run = old_failure(db, make_run)
    db.get(m.Setting, "judge_model").value = "openai::gpt-5.4"
    db.commit()
    assert client.post(f"/api/eval-runs/{run.id}/judge").status_code == 202
    for _ in range(50):
        time.sleep(0 if started else 0.02)
    assert started == [run.id]
    going, _, _ = make_run(status="running")
    assert client.post(f"/api/eval-runs/{going.id}/judge").status_code == 409
    assert client.post("/api/eval-runs/999999/judge").status_code == 404
    db.get(m.Setting, "openai_api_key").value = ""
    db.commit()
    assert "no OpenAI key" in client.post(f"/api/eval-runs/{run.id}/judge").json()["detail"]


# ── Found by the review ───────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("later", [False, True])
async def test_another_judge_in_settings_does_not_take_over_what_is_going(world, monkeypatch, later):  # noqa: F811
    """Otherwise answers could go from a judge on this computer to a company."""
    world.db.add_all([m.Setting(key="judge_model", value="local:1b"), m.Setting(key="openai_api_key", value="invented")])
    world.db.commit()
    asked, judge = [], Judge(GOOD)
    def client(db, ref):
        asked.append(ref)
        world.db.get(m.Setting, "judge_model").value = "openai::writer"
        world.db.commit()
        return judge, ref, None, None
    monkeypatch.setattr(llm_judge, "get_model_client", client)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(useJudge=not later))
    if later:
        asked.clear()
        world.db.get(m.Setting, "judge_model").value = "local:1b"
        world.db.commit()
        await judging.judge_saved(world.run_id)
    assert set(asked) == {"local:1b"} and sheet(world).judge.model == "local:1b" and sheet(world).judge.scored == 4


@pytest.mark.asyncio
@pytest.mark.parametrize("task", ["reasoning", "rag"])
async def test_a_judge_that_loses_its_key_stops_and_says_so(world, monkeypatch, task):  # noqa: F811
    world.db.add_all([m.Setting(key="judge_model", value="openai::writer"), m.Setting(key="openai_api_key", value="invented")])
    world.db.commit()
    real, calls = llm_judge.get_model_client, []
    def client(db, ref):
        calls.append(ref)
        if len(calls) > 2:
            return None, "writer", None, "There is no OpenAI key yet. You can add one in Settings."
        return Judge(GOOD), "writer", None, None
    monkeypatch.setattr(llm_judge, "get_model_client", client)
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(task, context="A document"))
    assert "There is no OpenAI key yet." in sheet(world).judge.problem and len(calls) == 3 and real


def test_scores_of_two_judges_are_not_put_side_by_side(client, db, make_run):
    from backend.services import answers
    runs = []
    for judge, value in (("openai::a", 1.0), ("groq::b", 0.25)):
        run, models, items = make_run(results=(("right", "right"),), dataset=db.get(m.GoldenDataset, runs[0][1].dataset_id) if runs else None, judgeModel=judge)
        for a in db.query(m.Answer).filter_by(run_id=run.id):
            answers.add_check(db, a.id, "llm_correctness", "judge", "unchecked", score=value, reason="x")
        runs.append((run, items[0], models[0]))
    a, b = (f"{r.id}:{model.id}" for r, _, model in runs)
    found = client.get("/api/comparison", params={"a": a, "b": b}).json()["sheet"]
    assert not [x for x in found["measures"] if x["key"].startswith("llm_")]
    assert "Two judges scored these runs, a and b, so their scores are left out." in found["notes"]


def test_the_same_model_from_two_companies_can_be_told_apart(client, db, make_run):
    from backend.services import answers
    two = [m.Model(name=f"{x}::same/name", family="cloud") for x in ("groq", "openrouter")]
    run, _, _ = make_run(models=two, results=(("right",), ("wrong",)), refusedSettings={"groq::same/name": ["seed"]})
    names = [x["name"] for x in client.get(f"/api/eval-runs/{run.id}/sheet").json()["models"]]
    assert names == ["same/name (Groq)", "same/name (OpenRouter)"] and answers
    assert "same/name (Groq) does not accept these settings: seed" in str(client.get(f"/api/eval-runs/{run.id}/sheet").json()["notes"])
