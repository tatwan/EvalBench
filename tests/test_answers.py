import itertools

import pytest
from sqlalchemy.exc import IntegrityError

from backend import models as db_models
from backend.scoring.answer_check import RULE_VERSION
from backend.services import answers, storage

_n = itertools.count(1)


@pytest.fixture()
def asked(db):
    """A run, a model and a dataset with one question."""
    n = next(_n)
    model = db_models.Model(name=f"answers-model-{n}", size_gb=1.0)
    dataset = db_models.GoldenDataset(name=f"answers-set-{n}", source="manual")
    run = db_models.EvalRun(status="completed", config_json={"taskType": "qa"})
    db.add_all([model, dataset, run])
    db.flush()
    item = db_models.GoldenItem(dataset_id=dataset.id, input="Q?", expected_output="Paris")
    db.add(item)
    db.commit()
    return run, model, dataset, item


def save(db, asked, **fields):
    run, model, _, item = asked
    return answers.save_answer(db, **{
        "run_id": run.id, "model_id": model.id, "item_id": item.id, "text": "Paris", "status": "answered", **fields})


def test_your_decision_beats_rule(db, asked):
    a = save(db, asked)
    answers.settle(db, a.id, "right")
    answers.add_check(db, a.id, "correct", "rule", "wrong")  # newer, but only a rule
    assert answers.decision(db, a.id).result == "right"
    answers.settle(db, a.id, "wrong")
    assert answers.decision(db, a.id).result == "wrong"


def test_undo_restores_rule(db, asked):
    a = save(db, asked)
    answers.add_check(db, a.id, "correct", "rule", "unclear", reason="No match", found="Rome")
    answers.settle(db, a.id, "right")
    answers.settle(db, a.id, "wrong")
    answers.unsettle(db, a.id)
    kept = answers.decision(db, a.id)
    assert (kept.result, kept.decided_by, kept.reason, kept.found) == ("unclear", "rule", "No match", "Rome")
    assert kept.rule_version == RULE_VERSION


def test_newest_rule_wins(db, asked):
    a = save(db, asked)
    answers.add_check(db, a.id, "correct", "rule", "wrong")
    answers.add_check(db, a.id, "correct", "rule", "right")
    assert answers.decision(db, a.id).result == "right"


def test_judge_never_decides(db, asked):
    a = save(db, asked)
    answers.add_check(db, a.id, "correct", "judge", "right", score=1.0)
    assert answers.decision(db, a.id) is None


def test_other_checks_do_not_decide(db, asked):
    a = save(db, asked)
    answers.add_check(db, a.id, "toxicity", "rule", "unchecked", score=0.1)
    assert answers.decision(db, a.id) is None


def test_decisions_for_a_whole_run_match(db, asked):
    first, second = save(db, asked), save(db, asked, trial=1)
    answers.add_check(db, first.id, "correct", "rule", "wrong")
    answers.settle(db, first.id, "right")
    got = answers.decisions_for_run(db, asked[0].id)
    assert got[first.id].result == "right" and second.id not in got


def test_only_right_or_wrong_can_be_settled(db, asked):
    a = save(db, asked)
    with pytest.raises(ValueError):
        answers.settle(db, a.id, "unclear")


def test_unknown_status_is_refused(db, asked):
    with pytest.raises(ValueError):
        save(db, asked, status="done")


def test_long_answer_is_not_cut(db, asked):
    a = save(db, asked, text="x" * 10_000)
    db.expire_all()
    assert db.get(db_models.Answer, a.id).text == "x" * 10_000


def test_one_answer_per_question_and_trial(db, asked):
    save(db, asked)
    with pytest.raises(IntegrityError):
        save(db, asked)
    db.rollback()


def test_dataset_in_use_blocked_by_answers(db, client, asked):
    dataset_id = asked[2].id
    assert not storage.dataset_is_used(db, dataset_id)
    save(db, asked)
    assert storage.dataset_is_used(db, dataset_id)
    assert client.delete(f"/api/datasets/{dataset_id}").status_code == 400


def test_a_model_with_answers_is_not_cleaned_up(db, asked):
    """Startup removes models Ollama no longer has, unless they have history."""
    save(db, asked)
    storage.upsert_models_from_ollama(db, [{"name": "another-model", "details": {}}])
    assert db.query(db_models.Model).filter_by(id=asked[1].id).first() is not None


def test_wipe_removes_answers_and_checks(db, client, asked):
    a = save(db, asked)
    answers.add_check(db, a.id, "correct", "rule", "right")
    assert client.post("/api/settings/wipe-data").status_code == 200
    assert db.query(db_models.Answer).count() == 0
    assert db.query(db_models.CheckRow).count() == 0
