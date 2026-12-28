import json

import pytest

from backend import models as m
from backend.services import dataset_seeder
from backend.services.task_info import BUILT_IN, task_of


@pytest.fixture()
def db(own_db):
    """The built-in sets as a new installation has them."""
    dataset_seeder.seed_if_empty(own_db)
    return own_db


def listed(client):
    return {d["id"]: d for d in client.get("/api/datasets").json()}


def named(db, name):
    return db.query(m.GoldenDataset).filter_by(name=name).one()


def add(db, name, rows, source="manual", version=1):
    dataset = m.GoldenDataset(name=name, source=source, schema_version=version)
    db.add(dataset)
    db.flush()
    db.add_all([m.GoldenItem(dataset_id=dataset.id, input=q, expected_output=a, context=c) for q, a, c in rows])
    db.commit()
    return dataset


ITEMS = [{"input": "Is this spam? Win now", "expectedOutput": "Spam"}]


# ── Built-in sets ─────────────────────────────────────────

def test_every_built_in_has_a_title_and_a_task(client):
    sets = {d["name"]: d for d in listed(client).values()}
    assert set(sets) == set(BUILT_IN) and len(sets) == 20
    assert all(d["builtIn"] and d["title"] and d["task"] for d in sets.values())
    maths, open_myths, myths = (sets[f"EvalBench {n}"] for n in ("GSM8K (Subset)", "TruthfulQA (Subset)", "TruthfulQA (MC v2)"))
    assert (maths["title"], maths["benchmark"], maths["task"]) == ("Math word problems", "GSM8K", "reasoning")
    assert (open_myths["task"], myths["task"]) == ("chat", "safety")


def test_a_new_installation_stores_the_task(db):
    assert {d.name: d.task for d in db.query(m.GoldenDataset)} == {name: b.task for name, b in BUILT_IN.items()}


def test_unchanged_set_labelled_derived_is_built_in(client, db):
    dataset = named(db, "EvalBench WinoGrande (Subset)")
    dataset.source = "manual:derived"
    db.commit()
    assert listed(client)[dataset.id]["builtIn"] is True
    assert client.delete(f"/api/datasets/{dataset.id}").status_code == 400


def test_an_edited_copy_under_a_built_in_name_is_your_own(client, db):
    original = named(db, "EvalBench GSM8K (Subset)")
    rows = [(i.input, i.expected_output, i.context) for i in db.query(m.GoldenItem).filter_by(dataset_id=original.id).order_by(m.GoldenItem.id)]
    copy = add(db, original.name, [*rows[:-1], (rows[-1][0], "7", None)], source="curated-inline")
    got = listed(client)[copy.id]
    assert (got["builtIn"], got["title"], got["benchmark"]) == (False, original.name, None)
    assert client.delete(f"/api/datasets/{copy.id}").status_code == 200


def test_a_set_an_older_version_shipped_is_built_in(client, db):
    """HumanEval as it was seeded until April 2026. Databases from then still have it."""
    db.query(m.GoldenItem).filter_by(dataset_id=named(db, "EvalBench HumanEval (Subset)").id).delete()
    db.delete(named(db, "EvalBench HumanEval (Subset)"))
    older = add(db, "EvalBench HumanEval (Subset)", source="curated-inline", rows=[
        ("Write a function `add(a, b)` that returns the sum of two integers.", "Return a + b.",
         json.dumps({"tests": "assert add(1, 2) == 3\nassert add(-5, 5) == 0\nassert add(10, 0) == 10\n"})),
        ("Write a function `is_palindrome(s)` that returns True if the string is a palindrome.",
         "Return True if s reads the same forwards and backwards.",
         json.dumps({"tests": "assert is_palindrome('racecar') is True\nassert is_palindrome('abba') is True\nassert is_palindrome('hello') is False\n"})),
        ("Write a function `factorial(n)` that returns n! for n >= 0.", "Return factorial of n.",
         json.dumps({"tests": "assert factorial(0) == 1\nassert factorial(5) == 120\nassert factorial(7) == 5040\n"})),
    ])
    assert listed(client)[older.id]["builtIn"] is True


# ── Your own sets ─────────────────────────────────────────

def test_own_dataset_keeps_its_task(client):
    made = client.post("/api/datasets", json={"name": "Mail", "task": "classification", "items": ITEMS}).json()
    content = json.dumps([{"input": "Is this spam?", "expected_output": "Spam"}])
    imported = client.post("/api/datasets/import", json={
        "name": "Mail 2", "task": "classification", "format": "json", "content": content}).json()
    for dataset in (made, imported):
        assert (dataset["task"], dataset["builtIn"], dataset["title"]) == ("classification", False, dataset["name"])
        assert client.get(f"/api/datasets/{dataset['id']}").json()["task"] == "classification"


def test_task_comes_from_the_template_or_is_unknown(client):
    from_template = client.post("/api/datasets", json={"name": "T", "source": "template:reasoning", "items": ITEMS}).json()
    unknown = client.post("/api/datasets", json={"name": "U", "items": ITEMS}).json()
    assert (from_template["task"], unknown["task"]) == ("reasoning", None)
    assert task_of("Anything", "template:nonsense") is None


def test_task_can_be_set_on_an_own_set(client):
    made = client.post("/api/datasets", json={"name": "Old set", "items": ITEMS}).json()
    changed = client.patch(f"/api/datasets/{made['id']}", json={"task": "qa"})
    assert changed.status_code == 200 and changed.json()["task"] == "qa"
    assert listed(client)[made["id"]]["task"] == "qa"
    assert client.patch(f"/api/datasets/{made['id']}", json={"task": "cooking"}).status_code == 422
    assert client.patch("/api/datasets/99999", json={"task": "qa"}).status_code == 404


def test_task_cannot_change_on_built_in(client, db):
    dataset = named(db, "EvalBench GSM8K (Subset)")
    assert client.patch(f"/api/datasets/{dataset.id}", json={"task": "chat"}).status_code == 400
    assert listed(client)[dataset.id]["task"] == "reasoning"


# ── Runs that used a set ──────────────────────────────────

def test_runs_are_counted_once_each(client, db):
    mine = add(db, "Mine", [("Q1", "1", None), ("Q2", "2", None)])
    first, second = (i.id for i in db.query(m.GoldenItem).filter_by(dataset_id=mine.id))
    model = m.Model(name="a:1b")
    db.add(model)
    db.flush()
    runs = [m.EvalRun(status="completed", config_json=config) for config in (
        {"taskType": "qa"}, {"taskType": "qa", "datasetId": mine.id}, {"taskType": "qa", "datasetId": mine.id}, None)]
    db.add_all(runs)
    db.flush()
    # The first is an old run: only its scores say which questions it used.
    db.add_all([m.EvalResult(run_id=runs[0].id, model_id=model.id, item_id=i, metric_name="f1", score=1) for i in (first, second)])
    db.add(m.Answer(run_id=runs[1].id, model_id=model.id, item_id=first, status="answered", text="1"))
    db.commit()
    assert listed(client)[mine.id]["runCount"] == 3
    assert client.get(f"/api/datasets/{mine.id}").json()["runCount"] == 3


def test_a_set_a_run_was_started_with_cannot_be_deleted(client, db):
    mine = add(db, "Mine", [("Q1", "1", None)])
    db.add(m.EvalRun(status="running", config_json={"taskType": "qa", "datasetId": mine.id}))
    db.commit()
    assert client.delete(f"/api/datasets/{mine.id}").status_code == 400


# ── Writing and importing your own ────────────────────────

def preview(client, content, task=None, format="csv"):
    return client.post("/api/datasets/import-preview", json={"name": "Mine", "format": format, "task": task, "content": content})


def said(response):
    assert response.status_code == 400
    return response.json()["detail"]


@pytest.mark.parametrize("content,words", [
    ("question,answer\nOne plus one?,2\nTwo plus two?,", "CSV row 3 has no expected answer."),
    ("question,answer\n,2", "CSV row 2 has no question."),
    ("question,answer\nHow much, in all?,2", "CSV row 2 has more columns than the first line. Text with a comma needs quotes around it."),
    ("one,two\na,b", "needs a column for the question and one for the expected answer"),
    ("question,answer\n", "There are no questions in it.")])
def test_a_bad_row_is_named_with_what_is_missing(client, content, words):
    assert words in said(preview(client, content))


@pytest.mark.parametrize("content,words", [
    ('[{"question": "Q", "answer": "A"}, {"question": "Q"}]', "JSON item 2 has no expected answer."),
    ('[{"question": "Q",]', "This is not valid JSON. Line 1"), ('{"a": 1}', "a list of questions"), ('["x"]', "JSON item 1 is not a question with an answer.")])
def test_bad_json_is_explained(client, content, words):
    assert words in said(preview(client, content, format="json"))


def test_a_spreadsheet_with_semicolons_and_long_texts_is_read(client):
    long = "word " * 60_000
    body = preview(client, f'document;question;answer\n"{long}";"Which, then?";yes', "rag").json()
    assert body["count"] == 1 and body["items"][0]["input"] == "Which, then?" and body["items"][0]["context"] == long.strip()


@pytest.mark.parametrize("task,content,words", [
    ("rag", "question,answer\nWho?,Ada", "CSV row 2 has no document."),
    ("code", "question,answer\nWrite add,a+b", "CSV row 2 has no tests."),
    ("embedding", "question,answer\nJapan?,Tokyo", "CSV row 2 has no candidates.")])
def test_what_a_task_needs_is_asked_for(client, task, content, words):
    assert words in said(preview(client, content, task))


def test_code_brings_its_tests(client):
    body = preview(client, 'question,answer,tests\nWrite add,adds,"assert add(1, 2) == 3"', "code").json()
    assert json.loads(body["items"][0]["context"]) == {"tests": "assert add(1, 2) == 3"}


def test_finding_text_brings_its_candidates(client):
    texts = ["Tokyo is in Japan.", "Paris is in France."]
    for right in ({"answer_index": 1}, {}):  # the index can be left out: the expected answer says which one
        body = preview(client, json.dumps([{"question": "France?", "answer": texts[1], "candidates": texts, **right}]), "embedding", "json").json()
        assert json.loads(body["items"][0]["context"]) == {"candidates": texts, "answer_index": 1}
    wrong = json.dumps([{"question": "France?", "answer": "Rome", "candidates": texts}])
    assert "JSON item 1 has an expected answer that is not one of its candidates." in said(preview(client, wrong, "embedding", "json"))


@pytest.mark.parametrize("task,answers,words", [
    ("reasoning", ["4", "about half", "$1,200"], "1 of 3 expected answers is not one number, such as “about half”."),
    ("knowledge", ["A", "b)", "Paris"], "1 of 3 expected answers is not a letter from A to E, such as “Paris”."),
    ("classification", ["one", "two", "three", "four"], "4 different labels"),
    ("qa", ["Paris", "It is the capital city of France and has many visitors"], "1 of 2 expected answers is long")])
def test_answers_that_do_not_suit_the_check_are_warned_about(client, task, answers, words):
    content = json.dumps([{"question": f"Q{i}", "answer": a} for i, a in enumerate(answers)])
    warned = preview(client, content, task, "json")
    assert warned.status_code == 200 and len(warned.json()["warnings"]) == 1 and words in warned.json()["warnings"][0]
    kept = client.post("/api/datasets/import", json={"name": "Mine", "format": "json", "task": task, "content": content})
    assert kept.status_code == 201  # warned about, not refused


@pytest.mark.parametrize("name", ["GSM8K (Expanded v2)", "MMLU (Expanded v2)", "BoolQ (Subset)", "TruthfulQA (MC v2)", "Classification v1", "RAG v1"])
def test_answers_that_suit_the_check_give_no_warning(client, db, name):
    dataset = named(db, f"EvalBench {name}")
    rows = [{"question": i.input, "answer": i.expected_output, "document": i.context} for i in db.query(m.GoldenItem).filter_by(dataset_id=dataset.id)]
    assert preview(client, json.dumps(rows), dataset.task, "json").json()["warnings"] == []


def test_written_questions_must_bring_what_their_task_needs(client):
    refused = client.post("/api/datasets", json={"name": "Docs", "task": "rag", "items": ITEMS})
    assert "Question 1 has no document." in said(refused)
    old = client.post("/api/datasets", json={"name": "Docs", "items": ITEMS}).json()
    assert "Question 1 has no document." in said(client.patch(f"/api/datasets/{old['id']}", json={"task": "rag"}))
    assert client.get(f"/api/datasets/{old['id']}").json()["task"] is None


def test_a_used_set_says_how_often_it_was_used(client, db):
    mine = add(db, "Mine", [("Q1", "1", None)])
    db.add(m.EvalRun(status="completed", config_json={"taskType": "qa", "datasetId": mine.id}))
    db.commit()
    assert "It was used in 1 run, so it cannot be deleted" in said(client.delete(f"/api/datasets/{mine.id}"))


def test_a_list_of_tests_is_run_as_tests(client):
    """A list kept as text is a harmless Python expression, so every wrong answer passed."""
    row = {"input": "Write add", "expected_output": "adds", "tests": ["assert add(1, 2) == 3", "assert add(2, 2) == 4"]}
    body = preview(client, json.dumps([row]), "code", "json").json()
    assert json.loads(body["items"][0]["context"]) == {"tests": "assert add(1, 2) == 3\nassert add(2, 2) == 4"}


@pytest.mark.parametrize("tests,why", [
    ("def check(candidate):\n    assert candidate(1, 2) == 3", "never check anything"), ('["assert add(1, 2) == 3"', "not Python"), ("x = 1", "never check anything")])
def test_tests_that_test_nothing_are_refused(client, tests, why):
    refused = preview(client, json.dumps([{"input": "Write add", "expected_output": "adds", "tests": tests}]), "code", "json")
    assert refused.status_code == 400 and why in refused.json()["detail"]


def test_tests_may_be_called_or_stand_in_a_loop(client):
    for tests in ("def check(f):\n    assert f(1, 2) == 3\ncheck(add)", "for a in range(3):\n    assert add(a, 0) == a"):
        assert preview(client, json.dumps([{"input": "Write add", "expected_output": "adds", "tests": tests}]), "code", "json").status_code == 200

