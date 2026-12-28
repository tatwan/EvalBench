"""What New run needs to know before a run, and what the server refuses to start."""
from math import ceil

import pytest

from backend import models as m
from backend.scoring import bertscore, code_sandbox


@pytest.fixture()
def db(own_db):
    return own_db


@pytest.fixture(autouse=True)
def nothing_starts(monkeypatch):
    async def run_eval(*_, **__):
        return None
    monkeypatch.setattr("backend.routers.eval_runs.run_eval", run_eval)


@pytest.fixture()
def ollama_has(monkeypatch):
    def set_to(models):
        async def list_models():
            return models
        monkeypatch.setattr("backend.routers.eval_runs.list_models", list_models)
    set_to([])
    return set_to


@pytest.fixture()
def world(db, ollama_has):
    """One set for math, one that does not say its task, a model that writes and one that finds text."""
    rows = {
        "math": m.GoldenDataset(name="Sums", source="manual", task="reasoning"),
        "untold": m.GoldenDataset(name="Old set", source="manual"),
        "search": m.GoldenDataset(name="Find it", source="manual", task="embedding"),
        "writer": m.Model(name="writer:1b", family="llama", size_gb=1), "finder": m.Model(name="bge-m3:latest", family="bert", size_gb=0.05)}
    db.add_all(rows.values())
    db.flush()
    db.add_all(m.GoldenItem(dataset_id=rows[k].id, input="Q", expected_output="1") for k in ("math", "untold", "search"))
    db.commit()
    return {key: row.id for key, row in rows.items()}


def start(client, world, dataset="math", models=("writer",), **more):
    return client.post("/api/eval-runs", json={
        "taskType": "reasoning", "datasetId": world[dataset], "modelIds": [world[k] for k in models], **more})


def test_a_set_made_for_another_task_is_refused(client, world):
    refused = start(client, world, taskType="qa")
    assert refused.status_code == 400 and "another task" in refused.json()["detail"]
    assert start(client, world).status_code == 201


def test_a_set_that_does_not_say_its_task_can_be_used(client, world):
    assert start(client, world, "untold").status_code == 201


def test_embedding_models_are_refused_for_math(client, world):
    refused = start(client, world, models=("writer", "finder"))
    assert refused.status_code == 400
    assert refused.json()["detail"].startswith("bge-m3 finds text and does not write answers")


def test_a_model_that_writes_is_refused_for_finding_text(client, world):
    refused = start(client, world, "search", taskType="embedding")
    assert refused.status_code == 400 and refused.json()["detail"].startswith("writer:1b writes answers")
    assert start(client, world, "search", ("finder",), taskType="embedding").status_code == 201


def test_what_ollama_says_decides_before_the_name(client, db, world, ollama_has):
    db.add(plain := m.Model(name="plain:1b", family="llama"))
    db.commit()
    ollama_has([{"name": "plain:1b", "capabilities": ["embedding"]}])
    assert start(client, {**world, "plain": plain.id}, models=("plain",)).status_code == 400


def test_cloud_models_are_checked_too(client, world):
    assert start(client, world, cloudModels=["openai::text-embedding-3-small"]).status_code == 400
    assert start(client, world, cloudModels=["openai::gpt-5.4-nano"]).status_code == 201
    assert start(client, world, cloudModels=["gpt-5.4-nano"]).json()["configJson"]["cloudModels"] == ["openai::gpt-5.4-nano"]  # an old link
    assert start(client, world, cloudModels=["nobody-knows"]).status_code == 400


def test_a_model_that_is_gone_is_not_left_out_in_silence(client, world):
    refused = start(client, {**world, "gone": 999}, models=("writer", "gone"))
    assert refused.status_code == 400 and "no longer here" in refused.json()["detail"]


def test_the_judge_can_be_off_for_one_run(client, db, world, ollama_has):
    ollama_has([{"name": "qwen3:1.7b", "capabilities": ["completion"]}])
    db.add(m.Setting(key="judge_model", value="qwen3:1.7b"))
    db.commit()
    on, off = start(client, world).json()["configJson"], start(client, world, useJudge=False).json()["configJson"]
    assert (on["useJudge"], on["judgeModel"]) == (True, "qwen3:1.7b")
    assert off["useJudge"] is False and off["judgeModel"] is None


def test_a_bar_in_whole_questions_survives_being_sent_as_a_share():
    assert all(ceil(n / total * total - 1e-9) == n for total in range(1, 301) for n in range(1, total + 1))


# ── What the page asks first ──────────────────────────────

def facts(client):
    return client.get("/api/eval-runs/facts").json()


def test_code_is_off_with_the_reason_where_there_is_no_sandbox(client, monkeypatch):
    monkeypatch.setattr(code_sandbox, "available", lambda: "macos")
    assert facts(client)["codeProblem"] is None
    monkeypatch.setattr(code_sandbox, "available", lambda: None)
    assert "sandbox" in facts(client)["codeProblem"]


def test_the_judge_and_what_it_lacks(client, db):
    assert facts(client)["judge"] is None
    db.add(judge := m.Setting(key="judge_model", value="gpt-5.4-nano"))
    db.commit()
    assert facts(client)["judge"] == {
        "model": "gpt-5.4-nano", "ref": "openai::gpt-5.4-nano", "provider": "openai", "problem": "There is no OpenAI key yet."}
    judge.value = "qwen3:1.7b"
    db.commit()
    assert facts(client)["judge"] == {"model": "qwen3:1.7b", "ref": "qwen3:1.7b", "provider": None, "problem": None}
    db.add(m.Setting(key="judge_enabled", value="false"))
    db.commit()
    assert facts(client)["judge"] is None


def test_the_tasks_a_judge_scores(client):
    judged = facts(client)["judgedTasks"]
    assert "summarization" in judged and "rag" in judged and "translation" not in judged


def test_a_large_download_is_announced(client, monkeypatch):
    monkeypatch.setattr(bertscore.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(bertscore, "_model_ready", False)
    for cached in (False, True):
        monkeypatch.setattr(bertscore, "_has_cached_model", lambda: cached)
        assert facts(client)["summariesDownload"] is not cached
    monkeypatch.setattr(bertscore.importlib.util, "find_spec", lambda name: None)
    monkeypatch.setattr(bertscore, "_has_cached_model", lambda: False)
    assert facts(client)["summariesDownload"] is False  # not installed, so nothing is fetched
