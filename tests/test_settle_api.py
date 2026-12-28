import pytest

from backend import models as m


@pytest.fixture()
def db(own_db):
    return own_db


def answer(db, run, model, item):
    return db.query(m.Answer).filter_by(run_id=run.id, model_id=model.id, item_id=item.id, trial=0).one().id


def put(client, answer_id, result):
    return client.put(f"/api/answers/{answer_id}/decision", json={"result": result})


def undo(client, answer_id):
    return client.delete(f"/api/answers/{answer_id}/decision")


def verdict(client, run):
    return client.get(f"/api/eval-runs/{run.id}/verdict").json()


def test_settle_changes_the_verdict_and_undo_restores_it(client, db, make_run):
    run, (a, b), items = make_run()
    before = verdict(client, run)
    assert before["pick"] == a.id
    wrong = answer(db, run, a, items[0]), answer(db, run, a, items[1])
    put(client, wrong[0], "wrong")
    settled = put(client, wrong[1], "wrong")
    assert settled.status_code == 200 and settled.json() == {
        "answerId": wrong[1], "result": "wrong", "decidedBy": "you", "found": "1", "reason": "You decided this."}
    assert verdict(client, run)["pick"] is None  # b has 1 of 2, under the bar
    assert undo(client, wrong[0]).json() == {
        "answerId": wrong[0], "result": "right", "decidedBy": "rule", "found": "1", "reason": "The rule said so."}
    undo(client, wrong[1])
    assert verdict(client, run) == before


def test_one_decision_can_be_enough(client, db, make_run):
    row = ["right"] * 8 + ["unclear", "wrong"]
    run, (llama, nemo), items = make_run(results=(row, row))
    before = verdict(client, run)
    assert before["kind"] == "waiting" and before["unclear"] == {str(llama.id): 1, str(nemo.id): 1}
    put(client, answer(db, run, llama, items[8]), "right")
    after = verdict(client, run)
    assert (after["kind"], after["wording"], after["pick"]) == ("pick", "just", llama.id)
    assert after["unclear"] == {str(nemo.id): 1}


@pytest.mark.parametrize("status", ["pending", "running", "cancel_requested"])
def test_cannot_settle_while_running(client, db, make_run, status):
    run, (a, _), items = make_run(status=status)
    answer_id = answer(db, run, a, items[0])
    for refused in (put(client, answer_id, "wrong"), undo(client, answer_id)):
        assert refused.status_code == 409 and "still going" in refused.json()["detail"]
    assert db.query(m.CheckRow).filter_by(decided_by="you").count() == 0


@pytest.mark.parametrize("task", ["summarization", "chat", "translation"])
def test_cannot_settle_a_summary(client, db, make_run, task):
    run, (a, _), items = make_run(task=task)
    refused = put(client, answer(db, run, a, items[0]), "right")
    assert refused.status_code == 400 and "no right or wrong" in refused.json()["detail"]


def test_cannot_settle_a_failed_answer(client, db, make_run):
    run, (a, _), items = make_run(results=(("failed", "right"), ("right", "right")))
    refused = put(client, answer(db, run, a, items[0]), "right")
    assert refused.status_code == 400 and "did not answer" in refused.json()["detail"]


def test_cannot_settle_a_later_attempt(client, db, make_run):
    run, (a, _), items = make_run(task="code")
    later = m.Answer(run_id=run.id, model_id=a.id, item_id=items[0].id, trial=1, text="x", status="answered")
    db.add(later)
    db.commit()
    refused = put(client, later.id, "right")
    assert refused.status_code == 400 and "first attempt" in refused.json()["detail"]


def test_settling_twice_keeps_the_newest(client, db, make_run):
    run, (a, _), items = make_run()
    answer_id = answer(db, run, a, items[0])
    put(client, answer_id, "wrong")
    assert put(client, answer_id, "right").json()["result"] == "right"
    assert verdict(client, run)["scores"][str(a.id)] == 2
    assert undo(client, answer_id).json()["decidedBy"] == "rule"


def test_an_old_run_can_be_settled_and_still_gives_no_pick(client, db, make_run):
    run, (a, _), items = make_run(evidence="rescored")
    assert put(client, answer(db, run, a, items[0]), "wrong").status_code == 200
    after = verdict(client, run)
    assert after["scores"][str(a.id)] == 1 and after["pick"] is None


def test_undo_without_a_rule_decision_says_it_is_not_checked(client, db, make_run):
    run, (a, _), items = make_run()
    answer_id = answer(db, run, a, items[0])
    db.query(m.CheckRow).filter_by(answer_id=answer_id).delete()
    db.commit()
    assert put(client, answer_id, "right").json()["found"] is None
    assert undo(client, answer_id).json() == {
        "answerId": answer_id, "result": "unchecked", "decidedBy": None, "found": None, "reason": ""}


def test_unknown_answer_and_unknown_result(client, db, make_run):
    assert put(client, 999, "right").status_code == undo(client, 999).status_code == 404
    run, (a, _), items = make_run()
    assert put(client, answer(db, run, a, items[0]), "unclear").status_code == 422
