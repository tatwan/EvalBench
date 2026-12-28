import asyncio
import json
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend import main
from backend import models as m
from backend.database import Base
from backend.routers.eval_runs import get_verdict
from backend.scoring import bertscore, code_sandbox, semantic_sim, toxicity
from backend.scoring.llm_judge import JudgeScore
from backend.services import answers, eval_runner, progress
from backend.services.generate import Embedded, Reply

pytestmark = pytest.mark.asyncio

MATH = [("Q1: 2+2?", "4"), ("Q2: 3+3?", "6")]
needs_sandbox = pytest.mark.skipif(code_sandbox.available() is None, reason="no sandbox here")


@pytest.fixture()
def world(tmp_path, monkeypatch):
    """A real database file with the runner pointed at it, and no large scoring models."""
    engine = create_engine(f"sqlite:///{tmp_path / 'run.db'}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(eval_runner, "SessionLocal", Session)
    for scorer in (semantic_sim, toxicity, bertscore):
        monkeypatch.setattr(scorer, "is_available", lambda: False)
    monkeypatch.setattr(bertscore, "compute_single", lambda *_: {})
    monkeypatch.setattr(bertscore, "readiness_state", lambda: "unavailable")
    db = Session()
    yield World(db, monkeypatch)
    db.close()
    engine.dispose()


class World:
    def __init__(self, db, monkeypatch):
        self.db, self.monkeypatch, self.asked = db, monkeypatch, []

    def run(self, task="reasoning", items=MATH, models=("a", "b"), context=None, **config):
        dataset = m.GoldenDataset(name="set", source="manual")
        rows = [m.Model(name=name, size_gb=n + 1.0) for n, name in enumerate(models)]
        self.db.add_all([dataset, *rows])
        self.db.flush()
        self.items = [m.GoldenItem(dataset_id=dataset.id, input=q, expected_output=e, context=context) for q, e in items]
        run = m.EvalRun(status="pending", config_json={
            "taskType": task, "datasetId": dataset.id, "modelIds": [r.id for r in rows], "bar": 0.5, **config})
        self.db.add_all([run, *self.items])
        self.db.commit()
        self.run_id, self.models = run.id, rows
        return run.id

    def answers_with(self, reply):
        """`reply(model, prompt, settings)` stands in for the model."""
        async def ask(db, model_name, prompt, settings=None):
            self.asked.append((model_name, prompt))
            got = reply(model_name, prompt, settings)
            if asyncio.iscoroutine(got):
                got = await got
            return got if isinstance(got, Reply) else said(got)
        self.monkeypatch.setattr(eval_runner, "ask", ask)

    def judged_by(self, judge):
        self.monkeypatch.setattr(eval_runner, "judge_is_enabled", lambda db: True)
        self.monkeypatch.setattr(eval_runner, "get_judge_model_name", lambda db: "judge")
        self.monkeypatch.setattr(eval_runner, "get_judge_client", lambda db: (object(), "judge", None, None))
        self.monkeypatch.setattr(eval_runner, "evaluate_with_llm", judge)

    def status(self):
        self.db.expire_all()
        return self.db.get(m.EvalRun, self.run_id)

    def verdict(self):
        self.db.expire_all()
        return get_verdict(self.run_id, None, self.db)

    def scores(self, name):
        """As the new pages read them."""
        return [c.score for c in self.db.query(m.CheckRow).join(m.Answer, m.Answer.id == m.CheckRow.answer_id)
                .filter(m.CheckRow.name == name, m.Answer.trial == 0).order_by(m.CheckRow.id)]

    def decisions(self):
        self.db.expire_all()
        found = answers.decisions_for_run(self.db, self.run_id)
        return [(a.item_id, found[a.id].result) for a in self.db.query(m.Answer).filter_by(trial=0) if a.id in found]


def said(text, status="answered", **rest):
    return Reply(**{"status": status, "text": text, "prompt_tokens": 5, "output_tokens": 7, "tps": 30.0, "total_s": 1.5,
                    "load_s": 0.1, "settings_used": {"temperature": 0, "seed": 1}, "digest": "d1", **rest})


def solve(model, prompt, settings=None):
    return "4" if "2+2" in prompt else "6"


# ── Order ─────────────────────────────────────────────────

async def test_never_two_questions_at_once(world):
    busy, most = 0, 0

    async def slow():
        nonlocal busy, most
        busy += 1
        most = max(most, busy)
        await asyncio.sleep(0.01)
        busy -= 1
        return "4"

    world.answers_with(lambda *_: slow())
    await eval_runner.run_eval(world.run())
    assert most == 1 and len(world.asked) == 4


async def test_models_run_in_turn(world):
    world.answers_with(solve)
    await eval_runner.run_eval(world.run())
    assert world.asked == [("a", MATH[0][0]), ("a", MATH[1][0]), ("b", MATH[0][0]), ("b", MATH[1][0])]


async def test_local_and_cloud_take_the_same_path(world):
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(models=("a",), cloudModels=["gpt-test"]))
    assert [name for name, _ in world.asked] == ["a", "a", "gpt-test", "gpt-test"]
    cloud = world.db.query(m.Model).filter_by(name="gpt-test").one()
    assert cloud.family == "cloud"
    verdict = world.verdict()
    assert verdict.scores == {world.models[0].id: 2, cloud.id: 2} and verdict.pick == world.models[0].id


# ── What is asked and stored ──────────────────────────────

async def test_rag_context_reaches_model(world):
    world.answers_with(lambda *_: "Paris")
    await eval_runner.run_eval(world.run("rag", [("Capital?", "Paris")], context="THE DOCUMENT says Paris."))
    assert all("THE DOCUMENT says Paris." in prompt for _, prompt in world.asked)
    assert [r for _, r in world.decisions()] == ["right", "right"]


async def test_answer_and_settings_are_stored_whole(world):
    world.answers_with(lambda *_: said("x" * 5000 + " 4", thinking="hmm", refused=["seed"]))
    await eval_runner.run_eval(world.run(models=("a",)))
    answer = world.db.query(m.Answer).first()
    assert len(answer.text) == 5002 and answer.thinking == "hmm" and answer.model_digest == "d1"
    assert (answer.prompt_tokens, answer.output_tokens, answer.tokens_per_second, answer.total_s) == (5, 7, 30.0, 1.5)
    assert answer.settings == {"temperature": 0, "seed": 1, "refused": ["seed"]}
    assert world.status().config_json["refusedSettings"] == {"a": ["seed"]}


async def test_summaries_are_asked_for(world):
    world.answers_with(lambda *_: "short")
    await eval_runner.run_eval(world.run("summarization", [("THE ARTICLE", "ref")], models=("a",)))
    assert world.asked == [("a", "Summarise this in one or two sentences.\n\nTHE ARTICLE")]


@pytest.mark.parametrize("task", ["summarization", "reasoning"])
async def test_new_summary_run_is_marked_as_asking(world, task):
    world.answers_with(lambda *_: "4")
    await eval_runner.run_eval(world.run(task))
    assert world.status().config_json["promptVersion"] == 2


async def test_a_run_that_fails_at_once_is_marked_too(world):
    await eval_runner.run_eval(world.run("summarization", modelIds=[]))
    assert (world.status().status, world.status().config_json["promptVersion"]) == ("failed", 2)


async def test_the_default_dataset_is_recorded(world):
    """Without it the verdict could not tell that questions are missing."""
    world.answers_with(solve)
    run_id = world.run()
    run = world.db.get(m.EvalRun, run_id)
    dataset_id = run.config_json["datasetId"]
    run.config_json = {k: v for k, v in run.config_json.items() if k != "datasetId"}
    world.db.commit()
    await eval_runner.run_eval(run_id)
    assert world.status().config_json["datasetId"] == dataset_id


# ── Right, wrong, unclear ─────────────────────────────────

async def test_unclear_not_written_as_zero(world):
    world.answers_with(lambda *_: "It is 4, not 5")
    await eval_runner.run_eval(world.run(items=MATH[:1], models=("a",)))
    assert [r for _, r in world.decisions()] == ["unclear"]
    assert world.scores("correct") == [None]
    assert world.verdict().kind == "waiting"


async def test_right_and_wrong_are_decided_for_each_answer(world):
    world.answers_with(lambda *_: "The answer is 4")
    await eval_runner.run_eval(world.run(models=("a",)))
    assert [r for _, r in world.decisions()] == ["right", "wrong"]


async def test_f1_agrees_with_the_check_on_multiple_choice(world):
    question = "Battery means:\nA. Stored energy\nB. Harmful contact"
    world.answers_with(lambda model, *_: "A battery refers to harmful contact." if model == "a" else "Hard to say.")
    await eval_runner.run_eval(world.run("knowledge", [(question, "B")]))
    assert [r for _, r in world.decisions()] == ["right", "unclear"]
    assert world.scores("f1") == [1.0]


async def test_cut_off_is_wrong_and_says_why(world):
    world.answers_with(lambda *_: said("", status="cut_off", thinking="so many thoughts"))
    await eval_runner.run_eval(world.run(models=("a",)))
    decision = answers.decision(world.db, world.db.query(m.Answer).first().id)
    assert decision.result == "wrong" and "ran out of room" in decision.reason
    assert world.verdict().wording == "below_bar"


async def test_non_numeric_math_answer_is_checked_as_fact(world):
    world.answers_with(lambda *_: "About half of them")
    await eval_runner.run_eval(world.run(items=[("How many?", "about half")], models=("a",)))
    assert [r for _, r in world.decisions()] == ["right"]


async def test_labels_come_from_the_dataset(world):
    world.answers_with(lambda *_: "This is Not Spam.")
    await eval_runner.run_eval(world.run("classification", [("one", "Spam"), ("two", "Not Spam")], models=("a",)))
    assert [r for _, r in world.decisions()] == ["wrong", "right"]


@pytest.mark.parametrize("task", ["summarization", "chat", "translation"])
async def test_tasks_without_right_and_wrong_get_scores_only(world, task):
    world.answers_with(lambda *_: "A short text")
    await eval_runner.run_eval(world.run(task, [("Text", "Some text")], models=("a",)))
    assert world.decisions() == [] and world.status().status == "completed"
    assert world.db.query(m.CheckRow).filter(m.CheckRow.score.isnot(None)).count() > 0
    assert world.verdict().kind == "no_pick_task"


# ── Failure and stopping ──────────────────────────────────

async def test_failed_answer_leaves_model_without_score(world):
    world.answers_with(lambda model, prompt, _: said("", status="failed", error="crashed")
                       if model == "a" and "2+2" in prompt else solve(model, prompt))
    await eval_runner.run_eval(world.run())
    a, b = world.models
    verdict = world.verdict()
    assert verdict.scores == {a.id: None, b.id: 2} and verdict.pick == b.id
    failed = world.db.query(m.Answer).filter_by(status="failed").one()
    assert (failed.model_id, failed.settings["error"]) == (a.id, "crashed")
    assert world.status().status == "completed" and world.status().config_json["errorCount"] == 1


async def test_every_model_failing_gives_no_pick(world):
    world.answers_with(lambda *_: said("", status="failed", error="crashed"))
    await eval_runner.run_eval(world.run())
    assert world.status().status == "failed" and world.verdict().wording == "unfinished"


async def test_a_rejected_model_is_not_asked_again(world):
    world.answers_with(lambda model, prompt, _: said("", status="failed", error="Error code: 401 - bad key")
                       if model == "a" else solve(model, prompt))
    await eval_runner.run_eval(world.run())
    assert [name for name, _ in world.asked] == ["a", "b", "b"]
    assert world.db.query(m.Answer).filter_by(status="failed").count() == 2


async def test_a_broken_scorer_does_not_lose_the_answer(world):
    world.answers_with(lambda *_: "4")
    world.monkeypatch.setattr(eval_runner, "_extra_scores", lambda *_: 1 / 0)
    await eval_runner.run_eval(world.run(models=("a",)))
    assert [r for _, r in world.decisions()] == ["right", "wrong"]
    assert world.status().status == "completed"


async def test_stop_keeps_finished_answers(world):
    def reply(model, prompt, _):
        if len(world.asked) == 3:  # asked while the third answer is being written
            run = world.db.get(m.EvalRun, world.run_id)
            run.status = "cancel_requested"
            world.db.commit()
        return solve(model, prompt)

    world.answers_with(reply)
    await eval_runner.run_eval(world.run())
    assert len(world.asked) == 3 and len(world.decisions()) == 3
    assert world.status().status == "cancelled"
    a, b = world.models
    assert world.verdict().scores == {a.id: 2, b.id: None}


async def test_interrupted_run_gives_no_verdict(world):
    hang = asyncio.Event()

    async def third():
        await hang.wait()

    world.answers_with(lambda model, prompt, _: third() if len(world.asked) == 3 else solve(model, prompt))
    task = asyncio.create_task(eval_runner.run_eval(world.run()))
    while len(world.asked) < 3:
        await asyncio.sleep(0.01)
    task.cancel()  # the app closes
    await asyncio.gather(task, return_exceptions=True)
    main.mark_interrupted_runs(world.db)  # the app starts again
    assert world.status().status == "failed"
    assert len(world.decisions()) == 2  # finished answers survive
    verdict = world.verdict()
    assert verdict.wording == "unfinished" and verdict.pick is None


async def test_wiping_during_a_run_leaves_nothing_behind(world):
    def reply(model, prompt, _):
        world.db.query(m.EvalRun).delete()
        world.db.commit()
        return "4"

    world.answers_with(reply)
    await eval_runner.run_eval(world.run())
    assert len(world.asked) == 1 and world.db.query(m.Answer).count() == 0


async def test_a_wiped_run_does_not_write_into_the_next_one(world):
    """After a wipe, ids start again, so the next run can have the old one's id."""
    def reply(model, prompt, _):
        if len(world.asked) == 1:
            old = world.db.query(m.EvalRun).one()
            config, old_id = old.config_json, old.id
            world.db.query(m.EvalRun).delete()
            world.db.add(m.EvalRun(id=old_id, status="running", config_json=config, timestamp=datetime(2030, 1, 1, tzinfo=timezone.utc)))
            world.db.commit()
        return "4"

    world.answers_with(reply)
    await eval_runner.run_eval(world.run())
    assert len(world.asked) == 1 and world.db.query(m.Answer).count() == 0
    assert world.status().status == "running"


# ── What a run leaves behind ──────────────────────────────

async def test_new_runs_leave_the_old_table_alone(world):
    """Old runs keep their rows there. A new run writes answers and checks, also when an answer fails or a judge scores it."""
    world.answers_with(lambda model, prompt, _: said("", status="failed", error="crashed") if model == "b" else solve(model, prompt))
    world.judged_by(lambda *_, **__: JudgeScore(0.75, "Good"))
    await eval_runner.run_eval(world.run())
    assert world.db.query(m.EvalResult).count() == 0
    assert world.db.query(m.Answer).count() == 4
    assert {n for (n,) in world.db.query(m.CheckRow.name).distinct()} == {"correct", "f1", "llm_correctness"}


async def test_a_run_says_how_far_it_got(world):
    world.answers_with(solve)
    await eval_runner.run_eval(world.run(models=("a",)))
    config = world.status().config_json
    assert (config["totalPairs"], config["completedPairs"], config["progressPhase"], config["bar"]) == (2, 2, "finished", 0.5)


async def test_progress_says_which_answer_and_how_it_went(world):
    world.answers_with(lambda *_: "4")
    run_id = world.run(models=("a",))
    seen = []
    world.monkeypatch.setattr(progress, "publish", lambda _, event: seen.append(event))
    await eval_runner.run_eval(run_id)
    done = [e for e in seen if e["type"] == "progress" and e.get("result")]
    assert [(e["modelId"], e["itemId"], e["result"], e["completed"], e["percent"]) for e in done] == [
        (world.models[0].id, world.items[0].id, "right", 1, 50), (world.models[0].id, world.items[1].id, "wrong", 2, 100)]
    assert [(e["found"], e["tps"]) for e in done] == [("4", 30.0), ("4", 30.0)]  # what the tile and the map show
    assert seen[-1]["type"] == "done" and seen[-1]["status"] == "completed"


# ── Judges ────────────────────────────────────────────────

async def test_judges_get_the_right_material(world):
    seen = []
    world.answers_with(lambda *_: "4")
    world.judged_by(lambda db, metric, question, answer, context_text="", expected_text="":
                    seen.append((metric, question, answer, context_text, expected_text)) or JudgeScore(0.75, "Good"))
    await eval_runner.run_eval(world.run(items=MATH[:1], models=("a",)))
    assert seen == [("llm_correctness", MATH[0][0], "4", MATH[0][0], "4")]
    check = world.db.query(m.CheckRow).filter_by(name="llm_correctness").one()
    assert (check.decided_by, check.result, check.score, check.reason) == ("judge", "unchecked", 0.75, "Good")


async def test_summary_judge_sees_article(world):
    seen = {}
    world.answers_with(lambda *_: "Short")
    world.judged_by(lambda db, metric, question, answer, context_text="", expected_text="":
                    seen.update({metric: context_text}) or JudgeScore(1.0, ""))
    await eval_runner.run_eval(world.run("summarization", [("THE ARTICLE", "ref")], models=("a",)))
    assert seen["llm_faithfulness"] == "THE ARTICLE"


async def test_a_run_can_leave_the_judge_out(world):
    world.answers_with(lambda *_: "4")
    world.judged_by(lambda *_, **__: pytest.fail("the judge was asked"))
    await eval_runner.run_eval(world.run(items=MATH[:1], models=("a",), useJudge=False))
    config = world.status().config_json
    assert (config["judgeSkipped"], config["judgeSkipReason"]) == (True, eval_runner.JUDGE_OFF)


async def test_a_judge_that_fails_is_not_a_zero(world):
    world.answers_with(lambda *_: "4")
    world.judged_by(lambda *_, **__: JudgeScore(None, "Judge API Error: down"))
    await eval_runner.run_eval(world.run(items=MATH[:1], models=("a",)))
    check = world.db.query(m.CheckRow).filter_by(name="llm_correctness").one()
    assert check.score is None and "down" in check.reason
    assert world.scores("llm_correctness") == [None]  # left out of every average
    assert world.verdict().pick == world.models[0].id


# ── Code ──────────────────────────────────────────────────

TESTS = json.dumps({"tests": "assert add(1, 2) == 3"})


@needs_sandbox
async def test_code_is_decided_by_the_first_attempt(world):
    def reply(model, prompt, settings):
        first = settings is None or settings.seed == 1
        return "```python\ndef add(a, b):\n    return a %s b\n```" % ("-" if first else "+")

    world.answers_with(reply)
    await eval_runner.run_eval(world.run("code", [("Write add", "adds")], models=("a",), context=TESTS))
    assert len(world.asked) == 3
    assert [r for _, r in world.decisions()] == ["wrong"]
    assert [a.trial for a in world.db.query(m.Answer).order_by(m.Answer.trial)] == [0, 1, 2]
    assert world.scores("pass_at_3") == [1.0]


@needs_sandbox
async def test_code_that_ran_out_of_room_is_not_run(world):
    world.answers_with(lambda *_: said("def add(a, b):\n    return a + b", status="cut_off"))
    await eval_runner.run_eval(world.run("code", [("Write add", "adds")], models=("a",), context=TESTS))
    assert [r for _, r in world.decisions()] == ["wrong"]


async def test_without_a_sandbox_code_is_switched_off(world):
    world.answers_with(lambda *_: "def add(a, b): return a + b")
    world.monkeypatch.setattr(code_sandbox, "available", lambda: None)
    await eval_runner.run_eval(world.run("code", [("Write add", "adds")], models=("a",), context=TESTS))
    assert world.asked == [] and world.status().status == "failed"
    assert "sandbox" in world.status().config_json["progressMessage"]


async def test_code_without_tests_is_unchecked(world):
    world.answers_with(lambda *_: "x = 1")
    world.monkeypatch.setattr(code_sandbox, "available", lambda: "macos")
    await eval_runner.run_eval(world.run("code", [("Write add", "adds")], models=("a",)))
    assert [r for _, r in world.decisions()] == ["unchecked"]
    assert world.scores("pass_at_3") == []


# ── Embeddings ────────────────────────────────────────────

async def test_embeddings_are_right_when_the_right_text_ranks_first(world):
    async def embed(db, name, texts):
        near, far = [1.0, 0.0], [0.0, 1.0]
        return Embedded([near, near, far] if name == "a" else [near, far, near], seconds=0.5, digest="d2")

    world.monkeypatch.setattr(eval_runner, "embed", embed)
    context = json.dumps({"candidates": ["cat", "car"], "answer_index": 0})
    await eval_runner.run_eval(world.run("embedding", [("kitten", "cat")], context=context))
    assert [r for _, r in world.decisions()] == ["right", "wrong"]
    answer = world.db.query(m.Answer).first()
    assert answer.tokens_per_second == 6.0 and answer.settings["speed_unit"] == "texts per second"
    assert world.scores("recall_at_3") == [1.0, 1.0] and world.scores("mrr") == [1.0, 0.5]


async def test_an_embedding_error_is_a_failure(world):
    async def embed(db, name, texts):
        return Embedded(error="does not support embeddings")

    world.monkeypatch.setattr(eval_runner, "embed", embed)
    context = json.dumps({"candidates": ["cat"], "answer_index": 0})
    await eval_runner.run_eval(world.run("embedding", [("kitten", "cat")], models=("a",), context=context))
    assert world.decisions() == [] and world.verdict().wording == "unfinished"
