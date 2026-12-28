import time

import pytest

from backend import models as m
from backend.services import answers, dataset_seeder
from backend.services.run_sheet import size_limits


@pytest.fixture()
def db(own_db):
    return own_db


@pytest.fixture(autouse=True)
def ollama_has(monkeypatch):
    """Say what Ollama has, or None when it is off."""
    def set_to(names):
        async def list_models():
            return None if names is None else [{"name": n} for n in names]
        monkeypatch.setattr("backend.routers.eval_runs.list_models", list_models)
    set_to([])
    return set_to


def sheet(client, run):
    response = client.get(f"/api/eval-runs/{run.id}/sheet")
    assert response.status_code == 200, response.text
    return response.json()


def cells(body):
    return {(c["modelId"], c["itemId"]): c for c in body["cells"]}


def item_of(client, run, item):
    return client.get(f"/api/eval-runs/{run.id}/items/{item.id}").json()


def score(db, run, model, item, **scores):
    """Scores as a new run keeps them."""
    answer = db.query(m.Answer).filter_by(run_id=run.id, model_id=model.id, item_id=item.id, trial=0).one()
    for name, value in scores.items():
        answers.add_check(db, answer.id, name, "judge" if name.startswith("llm_") else "rule", "unchecked", score=value)


@pytest.fixture()
def old_run(db, make_run):
    """A run from before answers were kept: everything is in the older table."""
    def make(task, rows, evidence="kept", **config):
        """rows: per model, per question, (text, {metric: score})."""
        run, models, items = make_run(task=task, results=[[None] * len(rows[0]) for _ in rows], evidence=evidence, **config)
        for model, row in zip(models, rows):
            for item, (text, scores) in zip(items, row):
                for name, value in scores.items():
                    db.add(m.EvalResult(run_id=run.id, model_id=model.id, item_id=item.id, metric_name=name,
                                        score=value, raw_output=text, error=False))
        db.commit()
        return run, models, items
    return make


# ── Size limits ───────────────────────────────────────────

@pytest.mark.parametrize("sizes,limits", [
    ([.3, .73, .78, 2.02, 3.83, 7.07], [1, 4]), ([.73, 1.36], [1]), ([2.02, 7.07], [4]), ([1.4], []), ([], []),
    ([.5, 1.5, 3, 6, 12], [1, 8]), ([2, 2], [])])
def test_size_limits(sizes, limits):
    assert size_limits(sizes) == limits


# ── The sheet ─────────────────────────────────────────────

def test_sheet_has_a_cell_for_every_pair(client, db, make_run, ollama_has):
    run, (a, b), items = make_run(results=(("right", "unclear"), ("wrong", None)))
    ollama_has([a.name])
    body = sheet(client, run)
    assert (body["runId"], body["status"], body["task"], body["datasetId"]) == (run.id, "completed", "reasoning", items[0].dataset_id)
    assert body["items"][0] == {"id": items[0].id, "question": "Question 0", "expected": "1"}
    assert body["models"][0] == {"id": a.id, "runId": run.id, "name": a.name, "sizeGb": 1.0, "tps": 40.0, "speedUnit": "tokens", "cloud": False,
                                 "installed": True, "thinksFirst": False, "ref": None}
    assert body["models"][1]["installed"] is False and body["sizeLimits"] == [1]
    found = cells(body)
    assert [found[k]["result"] for k in [(a.id, items[0].id), (a.id, items[1].id), (b.id, items[0].id), (b.id, items[1].id)]] == [
        "right", "unclear", "wrong", "none"]
    assert found[(b.id, items[1].id)]["answerId"] is None and len(body["cells"]) == 4
    first = found[(a.id, items[0].id)]
    assert (first["found"], first["decidedBy"], first["cutOff"], first["score"]) == ("1", "rule", False, None)
    assert body["lead"] is None and body["evidence"] is None


def test_ollama_off_means_cannot_tell(client, make_run, ollama_has):
    ollama_has(None)
    run, _, _ = make_run()
    assert [x["installed"] for x in sheet(client, run)["models"]] == [None, None]


def test_long_questions_are_cut_and_built_in_sets_have_their_title(client, db, make_run):
    dataset_seeder.seed_if_empty(db)
    math = db.query(m.GoldenDataset).filter_by(name="EvalBench GSM8K (Subset)").one()
    run, _, _ = make_run(dataset=math)
    assert sheet(client, run)["datasetTitle"] == "Math word problems"
    own, _, items = make_run()
    items[0].input = "x" * 500
    db.commit()
    body = sheet(client, own)
    assert len(body["items"][0]["question"]) == 300 and body["datasetTitle"].startswith("set-")
    assert item_of(client, own, items[0])["item"]["question"] == "x" * 500


def test_sheet_during_a_run_shows_what_is_in(client, db, make_run):
    run, (a, b), items = make_run(status="running", results=(("right", None), (None, None)), progressPhase="running")
    saved = answers.save_answer(db, run_id=run.id, model_id=a.id, item_id=items[1].id, text="1", status="answered")
    body = sheet(client, run)
    assert (body["status"], body["phase"]) == ("running", "running")
    found = cells(body)
    assert found[(a.id, items[0].id)]["result"] == "right"
    waiting = found[(a.id, items[1].id)]  # answered, and being checked at this moment
    assert (waiting["answerId"], waiting["result"]) == (saved.id, "none")
    assert body["problems"] == []


def test_your_decision_is_on_the_sheet(client, db, make_run):
    run, (a, _), items = make_run()
    answer_id = cells(sheet(client, run))[(a.id, items[0].id)]["answerId"]
    client.put(f"/api/answers/{answer_id}/decision", json={"result": "wrong"})
    cell = cells(sheet(client, run))[(a.id, items[0].id)]
    assert (cell["result"], cell["decidedBy"], cell["found"]) == ("wrong", "you", "1")


def test_failed_answer_is_none_not_wrong(client, db, make_run):
    run, (a, b), items = make_run(results=(("right", "failed"), ("right", "right")))
    failed = db.query(m.Answer).filter_by(status="failed").one()
    failed.settings = {"error": "it crashed"}
    db.commit()
    body = sheet(client, run)
    assert cells(body)[(a.id, items[1].id)]["result"] == "none"
    assert [c["failed"] for c in body["cells"]] == [False, True, False, False]  # tried, not still waiting
    assert body["problems"] == [f"{a.name} could not answer 1 of 2 questions, so it has no score. Reason: it crashed"]
    shown = item_of(client, run, items[1])["answers"][0]
    assert (shown["status"], shown["result"], shown["reason"]) == ("failed", "none", "it crashed")


@pytest.mark.parametrize("status,phase,why", [
    ("cancelled", "cancelled", "The run was stopped"), ("failed", "interrupted", "EvalBench closed")])
def test_a_run_that_ended_early_names_who_has_no_score(client, make_run, status, phase, why):
    run, (a, b), _ = make_run(status=status, progressPhase=phase, results=(("right", "right"), ("right", None)))
    assert sheet(client, run)["problems"] == [f"{why} before {b.name} had finished, so it has no score."]


def test_a_run_that_could_not_start_says_why(client, make_run):
    run, _, _ = make_run(status="failed", progressPhase="failed", progressMessage="There is no sandbox.",
                         results=((None, None), (None, None)))
    assert sheet(client, run)["problems"] == ["There is no sandbox."]


# ── Scores ────────────────────────────────────────────────

def test_a_new_summary_run_leads_with_one_score(client, db, make_run):
    run, (a, b), items = make_run(task="summarization", results=(("unchecked", "unchecked"), ("unchecked", "failed")))
    score(db, run, a, items[0], rougeL=0.4, rouge1=0.6, perplexity=9.0)
    score(db, run, a, items[1], rougeL=0.6, rouge1=0.8)
    score(db, run, b, items[0], rougeL=0.1)
    body = sheet(client, run)
    assert body["lead"]["key"] == "rougeL" and body["lead"]["label"] == "Same words in order"
    assert body["lead"]["values"] == {str(a.id): pytest.approx(0.5), str(b.id): 0.1}
    assert [x["key"] for x in body["measures"]] == ["rougeL", "rouge1"]
    assert body["measures"][1]["values"][str(b.id)] is None
    assert cells(body)[(a.id, items[1].id)]["score"] == 0.6
    assert body["problems"] == [f"{b.name} could not answer 1 of 2 questions. Its scores leave them out."]


def test_chat_has_no_lead_score(client, db, make_run):
    run, (a, _), items = make_run(task="chat", results=(("unchecked",), ("unchecked",)))
    score(db, run, a, items[0], distinct1=0.8, semantic_sim=0.9)
    body = sheet(client, run)
    assert body["lead"] is None and [x["key"] for x in body["measures"]] == ["distinct1"]
    assert body["cells"][0]["score"] is None


def test_judge_scores_are_shown_and_a_failed_one_is_said(client, db, make_run):
    run, (a, _), items = make_run(results=(("right", "right"), ("right", "right")))
    score(db, run, a, items[0], llm_correctness=0.75)
    score(db, run, a, items[1], llm_correctness=None)
    body = sheet(client, run)
    judge = body["judge"]
    assert judge["measures"][0]["key"] == "llm_correctness" and judge["measures"][0]["values"][str(a.id)] == 0.75
    assert (judge["state"], judge["scored"], judge["total"], judge["requests"]) == ("partly", 1, 4, 3)
    assert body["measures"] == []  # apart from the scores by rule


def test_notes_say_what_was_different(client, db, make_run):
    from backend.services.eval_runner import JUDGE_OFF
    db.add(m.Model(name="cloud-x", family="cloud"))
    run, (a, b), _ = make_run(judgeSkipped=True, judgeSkipReason=JUDGE_OFF, cloudModels=["cloud-x"],
                              refusedSettings={"cloud-x": ["temperature", "seed"]})
    db.query(m.Answer).filter_by(model_id=b.id).first().settings = {"always_thinks": True}
    db.commit()
    body = sheet(client, run)
    assert {x["name"]: x["thinksFirst"] for x in body["models"]} == {"cloud-x": False, a.name: False, b.name: True}
    assert body["notes"] == [
        "cloud-x does not accept these settings: temperature, seed. Its answers may change from run to run.",
        f"{b.name} always thinks before it answers, so it got more room and takes longer."]
    other, _, _ = make_run(judgeSkipped=True, judgeSkipReason="No key is set.")
    assert sheet(client, other)["judge"]["problem"] == "No key is set." and body["judge"]["problem"] is None


# ── Old runs ──────────────────────────────────────────────

def test_old_translation_run_reads_the_older_table(client, db, old_run):
    long = "mot " * 500
    run, (a, b), items = old_run("translation", [
        [("Bonjour", {"chrf": 0.5, "bleu": 0.2, "tokens_per_second": 45.0}), (long, {"chrf": 0.7, "tokens_per_second": 55.0})],
        [("Salut", {"chrf": 0.1, "tokens_per_second": 60.0}), ("Oui", {"chrf": 0.3})]])
    body = sheet(client, run)
    assert body["evidence"] == "kept" and body["lead"]["key"] == "chrf"
    assert body["lead"]["values"] == {str(a.id): pytest.approx(0.6), str(b.id): pytest.approx(0.2)}
    assert [x["tps"] for x in body["models"]] == [50.0, 60.0]
    cell = cells(body)[(a.id, items[0].id)]
    assert (cell["result"], cell["score"], cell["answerId"]) == ("unchecked", 0.5, None)
    first, second = (item_of(client, run, i)["answers"][0] for i in items)
    assert (first["text"], first["cutShort"], first["status"], first["score"]) == ("Bonjour", False, "answered", 0.5)
    assert second["cutShort"] is True


def test_an_old_error_is_not_shown_as_the_answer(client, db, old_run):
    run, _, (item,) = old_run("translation", [[("connection refused", {"chrf": 0.0})]])
    db.query(m.EvalResult).update({"error": True})
    db.commit()
    shown = item_of(client, run, item)["answers"][0]
    assert (shown["status"], shown["text"], shown["reason"], shown["score"]) == ("failed", "", "connection refused", None)


def test_old_judge_notes_are_not_shown_as_the_answer(client, old_run):
    run, _, (item,) = old_run("summarization", [[("Short.\n\n--- Judge Rationale ---\nGood", {"llm_coherence": 1.0})]])
    assert item_of(client, run, item)["answers"][0]["text"] == "Short."


def test_old_embedding_run_counts_what_ranked_first(client, old_run):
    run, (a, b), items = old_run("embedding", [
        [("{}", {"recall_at_1": 1.0}), ("{}", {"recall_at_1": 1.0})], [("{}", {"recall_at_1": 0.0}), ("{}", {"recall_at_1": 1.0})]])
    body = sheet(client, run)
    assert body["models"][0]["speedUnit"] == "texts" and body["models"][0]["tps"] is None
    assert [c["result"] for c in body["cells"]] == ["right", "right", "wrong", "right"]
    found = client.get(f"/api/eval-runs/{run.id}/verdict").json()
    assert found["scores"] == {str(a.id): 2, str(b.id): 1} and found["pick"] is None


def test_invalid_run_sends_no_scores(client, db, old_run):
    run, _, (item,) = old_run("rag", [[("Paris", {"exact_match": 1.0, "f1": 1.0, "faithfulness": 0.9})]], evidence="invalid")
    body = sheet(client, run)
    assert (body["evidence"], body["evidenceReason"]) == ("invalid", "never_shown")
    assert body["lead"] is None and body["measures"] == [] and body["cells"][0]["score"] is None
    shown = item_of(client, run, item)["answers"][0]
    assert (shown["text"], shown["score"], shown["result"]) == ("Paris", None, "unchecked")
    summary, _, (item,) = old_run("summarization", [[("Text", {"rougeL": 0.4})]], evidence="invalid", evidenceReason="never_asked")
    body = sheet(client, summary)
    assert body["evidenceReason"] == "never_asked" and body["lead"] is None and body["cells"][0]["score"] is None
    assert item_of(client, summary, item)["answers"][0]["score"] is None


def test_invalid_judge_scores_are_left_out(client, old_run):
    run, _, _ = old_run("summarization", [[("Text", {"rougeL": 0.4, "llm_coherence": 0.9})]], invalidMetrics=["llm_coherence"])
    assert [x["key"] for x in sheet(client, run)["measures"]] == ["rougeL"]


# ── One question ──────────────────────────────────────────

def test_item_gives_whole_text_for_every_model(client, db, make_run):
    run, (a, b), items = make_run(results=(("right", "right"), ("wrong", None)))
    answer = db.query(m.Answer).filter_by(run_id=run.id, model_id=a.id, item_id=items[0].id).one()
    answer.text, answer.output_tokens, answer.status = "<b>" + "word " * 5000, 5000, "cut_off"
    items[0].context = "The document"
    db.commit()
    body = item_of(client, run, items[0])
    assert body["item"] == {"id": items[0].id, "question": "Question 0", "expected": "1", "context": "The document"}
    first, second = body["answers"]
    assert first == {"modelId": a.id, "answerId": answer.id, "text": answer.text, "cutShort": False, "status": "cut_off",
                     "outputTokens": 5000, "result": "right", "found": "1", "reason": "The rule said so.", "decidedBy": "rule", "score": None, "judged": []}
    assert second["modelId"] == b.id and second["result"] == "wrong"
    missing = item_of(client, run, items[1])["answers"][1]
    assert (missing["answerId"], missing["status"], missing["text"], missing["result"]) == (None, "missing", "", "none")
    assert cells(sheet(client, run))[(a.id, items[0].id)]["cutOff"] is True


def test_unknown_run_and_question(client, make_run):
    run, _, _ = make_run()
    _, _, others = make_run()
    assert client.get("/api/eval-runs/999/sheet").status_code == 404
    assert client.get(f"/api/eval-runs/999/items/{others[0].id}").status_code == 404
    assert client.get(f"/api/eval-runs/{run.id}/items/{others[0].id}").status_code == 404


# ── All runs ──────────────────────────────────────────────

def test_summaries_match_each_verdict(client, db, make_run, old_run):
    make_run(durationSeconds=12.5)
    make_run(results=(("unclear", "right"), ("right", "wrong")), bar=1.0)
    make_run(status="running", results=(("right", None), (None, None)))
    make_run(evidence="rescored")
    make_run(status="cancelled", results=(("right", "right"), ("right", None)), task="Classification")
    old_run("embedding", [[("{}", {"recall_at_1": 1.0})]])
    old_run("translation", [[("Oui", {"chrf": 0.4, "tokens_per_second": 45.0})]])
    old_run("rag", [[("Paris", {"f1": 1.0})]], evidence="invalid")
    found = client.get("/api/eval-runs/summaries").json()
    assert [x["id"] for x in found] == sorted((x["id"] for x in found), reverse=True) and len(found) == 8
    for x in found:
        assert x["verdict"] == client.get(f"/api/eval-runs/{x['id']}/verdict").json()
        body = client.get(f"/api/eval-runs/{x['id']}/sheet").json()
        for key in ("status", "phase", "task", "datasetId", "datasetTitle", "evidence", "evidenceReason", "timestamp"):
            assert x[key] == body[key], key
        assert x["models"] == [{k: one[k] for k in ("id", "name", "tps", "speedUnit")} for one in body["models"]]
    first = found[-1]
    assert (first["durationS"], first["pairs"]) == (12.5, 4)
    assert [x["pairs"] for x in found[:3]] == [1, 1, 1] and found[-3]["pairs"] == 1


def test_summaries_of_200_runs_take_under_a_second(client, db):
    data = m.GoldenDataset(name="big", source="manual")
    models = [m.Model(name=f"m{i}", size_gb=i + 1) for i in range(5)]
    db.add_all([data, *models])
    db.flush()
    items = [m.GoldenItem(dataset_id=data.id, input="Q", expected_output="1") for _ in range(10)]
    runs = [m.EvalRun(status="completed", config_json={
        "taskType": "reasoning", "datasetId": data.id, "modelIds": [x.id for x in models]}) for _ in range(200)]
    db.add_all([*items, *runs])
    db.flush()
    pairs = [(r.id, x.id, i.id) for r in runs for x in models for i in items]
    db.bulk_insert_mappings(m.Answer, [
        {"id": n, "run_id": r, "model_id": x, "item_id": i, "trial": 0, "text": "word " * 200, "status": "answered",
         "tokens_per_second": 5.0} for n, (r, x, i) in enumerate(pairs, 1)])
    db.bulk_insert_mappings(m.CheckRow, [
        {"answer_id": n, "name": "correct", "result": "right" if n % 3 else "wrong", "decided_by": "rule"}
        for n in range(1, len(pairs) + 1)])
    db.commit()
    started = time.perf_counter()
    found = client.get("/api/eval-runs/summaries").json()
    seconds = time.perf_counter() - started
    assert len(found) == 200 and found[0]["pairs"] == 50 and seconds < 1, seconds
