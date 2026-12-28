import csv
import io

import pytest

from backend import models as m
from backend.services import answers


@pytest.fixture()
def db(own_db):
    return own_db


def export(client, run, format):
    found = client.get(f"/api/eval-runs/{run.id}/export", params={"format": format})
    assert found.status_code == 200, found.text
    return found


def table(client, run):
    return list(csv.DictReader(io.StringIO(export(client, run, "csv").text)))


def first_answer(db, run):
    return db.query(m.Answer).filter_by(run_id=run.id).order_by(m.Answer.id).first()


def test_export_has_your_decisions(client, db, make_run):
    run, (a, b), items = make_run(results=(("right", "unclear"), ("right", "failed")))
    answers.add_check(db, first_answer(db, run).id, "f1", "rule", "unchecked", score=0.5)
    client.put(f"/api/answers/{first_answer(db, run).id}/decision", json={"result": "wrong"})
    rows = table(client, run)
    assert rows[0] == {"run": str(run.id), "model": a.name, "question": "Question 0", "expected": "1", "answer": "1",
                       "result": "wrong", "decided by": "you", "reason": "You decided this.", "f1": "0.5"}
    assert [(r["model"], r["result"]) for r in rows] == [(a.name, "wrong"), (a.name, "unclear"), (b.name, "right"), (b.name, "none")]
    body = export(client, run, "json").json()
    assert {"run_id", "status", "config", "created_at", "results", "answers", "verdict"} == set(body)
    assert body["answers"][0]["decided_by"] == "you" and body["answers"][0]["scores"] == {"f1": 0.5}
    assert body["verdict"]["scores"][str(a.id)] == 0


@pytest.mark.parametrize("text,shown", [
    ('=HYPERLINK("http://x")', "'=HYPERLINK(\"http://x\")"), ("+1+1", "'+1+1"), ("-2+3", "'-2+3"), ("@SUM(A1)", "'@SUM(A1)"),
    ("\t=1+1", "'\t=1+1"), ("-5", "-5"), ("+3.5", "+3.5"), ("-1,200", "-1,200"), ("- a list", "'- a list"), ("a=b", "a=b"), ("", "")])
def test_csv_does_not_start_a_formula(client, db, make_run, text, shown):
    run, _, items = make_run()
    first_answer(db, run).text = text
    items[0].input = text or "Q"
    db.commit()
    row = table(client, run)[0]
    assert row["answer"] == shown and row["question"] == (shown or "Q")
    assert export(client, run, "json").json()["answers"][0]["text"] == text  # only a spreadsheet needs this


def test_markdown_has_the_verdict_first(client, db, make_run):
    run, (a, b), items = make_run(results=(("right", "right"), ("right", "wrong")))
    items[1].input = "Is a | b\n<b>bold</b>?"
    db.commit()
    text = export(client, run, "md").text
    lines = text.splitlines()
    assert lines[0] == f"# Pick {a.name}, but only just"
    assert "2 of 2" in lines[2] and b.name in lines[2]
    assert f"| {a.name} | 2 of 2 | 1.0 GB | 40 tokens a second |" in lines
    assert "| Is a \\| b &lt;b&gt;bold&lt;/b&gt;? | 1 | right | wrong |" in lines


@pytest.mark.parametrize("results,config,title", [
    ((("right", "right"), ("right", "right")), {}, "# Pick {a}. It matches {b}"),
    ((("right", "right"),), {}, "# Pick {a}. It clears your bar"),
    ((("wrong", "wrong"),), {}, "# None of these is good enough yet"),
    ((("failed", "failed"),), {}, "# No local model finished"),
    ((("unclear", "right"),), {}, "# Almost there. 1 answer needs you"),
    ((("right", "right"),), {"evidence": "rescored"}, "# No pick from this old run. Its scores are corrected"),
    ((("right", "right"),), {"evidence": "kept"}, "# No pick from this old run. Its scores are unchanged"),
    ((("right", "right"),), {"evidence": "invalid"}, "# These old scores don't count. Run it again"),
    ((("unchecked", "unchecked"),), {"task": "translation"}, "# No pick for translation. Read and compare")])
def test_markdown_title_says_what_the_page_says(client, make_run, results, config, title):
    run, models, _ = make_run(results=results, **config)
    names = dict(zip("ab", (x.name for x in models)))
    assert export(client, run, "md").text.splitlines()[0] == title.format(**names)


def test_old_run_still_exports(client, db, make_run):
    run, (a,), (item,) = make_run(task="translation", results=((None,),), evidence="kept")
    db.add(m.EvalResult(run_id=run.id, model_id=a.id, item_id=item.id, metric_name="chrf", score=0.5, raw_output="=Oui", error=False))
    db.commit()
    assert table(client, run) == [{"run_id": str(run.id), "model_id": str(a.id), "item_id": str(item.id), "metric_name": "chrf",
                                   "score": "0.5", "raw_output": "'=Oui", "error": "False"}]
    body = export(client, run, "json").json()
    assert body["results"][0]["raw_output"] == "=Oui" and body["answers"] == [] and body["verdict"]["pick"] is None
    assert "| 50 |" in export(client, run, "md").text


def test_export_of_nothing(client, make_run):
    assert client.get("/api/eval-runs/999/export").status_code == 404
    run, _, _ = make_run()
    assert client.get(f"/api/eval-runs/{run.id}/export?format=pdf").status_code == 422
