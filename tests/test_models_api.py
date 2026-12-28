import pytest

from backend import models as m
from backend.services import ollama
from backend.services.ollama import kind_of


@pytest.fixture()
def db(own_db):
    return own_db


@pytest.fixture()
def ollama_has(monkeypatch):
    """Say what Ollama answers: a list of models, or None when it is off."""
    def set_to(models):
        async def list_models():
            return models
        for user in ("models", "arena"):
            monkeypatch.setattr(f"backend.routers.{user}.list_models", list_models)
    return set_to


def tag(name, *abilities, family="llama"):
    return {"name": name, "size": 2_000_000_000, "details": {"family": family}, "capabilities": list(abilities)}


def add(db, *names, family="llama"):
    rows = [m.Model(name=name, family=family) for name in names]
    db.add_all(rows)
    db.commit()
    return rows


def listed(client):
    return {model["name"]: model for model in client.get("/api/models").json()}


# ── Ollama off, and Ollama without models ─────────────────

def test_ollama_off_means_cannot_tell(client, db, ollama_has):
    add(db, "a:1b")
    ollama_has(None)
    assert listed(client)["a:1b"]["isInstalled"] is None


def test_ollama_off_deletes_nothing(client, db, ollama_has):
    add(db, "never-used:1b")
    ollama_has(None)
    found = client.post("/api/models/discover")
    assert found.status_code == 200 and [x["isInstalled"] for x in found.json()] == [None]
    assert db.query(m.Model).count() == 1


def test_no_models_is_not_the_same_as_off(client, db, ollama_has):
    used, unused = add(db, "used:1b", "never-used:1b")
    db.add(m.ArenaBattle(model_a_id=used.id, model_b_id=used.id, prompt="p", winner="tie"))
    db.commit()
    ollama_has([])
    assert {x["isInstalled"] for x in listed(client).values()} == {False}
    client.post("/api/models/discover")
    assert [x.name for x in db.query(m.Model)] == ["used:1b"]


def test_a_model_pulled_while_the_app_is_open_is_listed(client, db, ollama_has):
    used = add(db, "used-long-ago:1b")[0]
    ollama_has([tag("new:1b", "completion")])
    assert listed(client)["new:1b"]["isInstalled"] is True
    assert listed(client)["new:1b"]["id"] and db.query(m.Model).count() == 2  # once, and nothing is removed by looking
    assert db.query(m.Model).filter_by(id=used.id).count() == 1


@pytest.mark.asyncio
async def test_the_client_tells_off_from_empty(monkeypatch):
    async def status(result):
        return result
    monkeypatch.setattr(ollama, "check_status", lambda: status({"ok": False, "models": []}))
    assert await ollama.list_models() is None
    monkeypatch.setattr(ollama, "check_status", lambda: status({"ok": True, "models": []}))
    assert await ollama.list_models() == []


def test_the_arena_says_when_ollama_is_off(client, db, ollama_has):
    add(db, "a:1b", "b:1b")
    ollama_has(None)
    refused = client.get("/api/arena/matchup")
    assert refused.status_code == 400 and "Ollama is not running" in refused.json()["detail"]


def test_a_model_that_a_run_names_keeps_its_place(client, db, ollama_has):
    """Its number would go to the next model, and the run would ask that one."""
    going, unused = add(db, "in-a-run:1b", "never-used:1b")
    db.add(m.EvalRun(status="running", config_json={"taskType": "reasoning", "modelIds": [going.id]}))
    db.commit()
    ollama_has([tag("new:1b", "completion")])
    client.post("/api/models/discover")
    assert {x.name for x in db.query(m.Model)} == {"in-a-run:1b", "new:1b"}


# ── What a model is for ───────────────────────────────────

def test_all_minilm_is_for_embeddings(client, db, ollama_has):
    ollama_has([tag("all-minilm:latest", "embedding", family="bert"), tag("qwen3:1.7b", "completion", "tools", "thinking")])
    client.post("/api/models/discover")
    models = listed(client)
    assert (models["all-minilm:latest"]["kind"], models["qwen3:1.7b"]["kind"]) == ("embeddings", "answers")
    assert models["qwen3:1.7b"]["abilities"] == ["completion", "tools", "thinking"]


@pytest.mark.parametrize("name,family,abilities,kind", [
    ("all-minilm:latest", "bert", None, "embeddings"), ("all-minilm:latest", None, [], "embeddings"),
    ("nomic-embed-text-v2-moe", "nomic-bert-moe", None, "embeddings"), ("embeddinggemma:300m", "gemma3", None, "embeddings"),
    ("llama3.2:3b", "llama", None, "answers"), ("gpt-5.4-nano", "cloud", None, "answers"),
    # what Ollama says goes before what the name suggests
    ("my-embed-chat", "llama", ["completion"], "answers"), ("plain-name", "gemma3", ["embedding"], "embeddings"),
])
def test_kind_without_ollama_comes_from_the_name(name, family, abilities, kind):
    assert kind_of(name, family, abilities) == kind


@pytest.mark.parametrize("on", [True, False])
def test_cloud_model_is_never_installed(client, db, ollama_has, on):
    add(db, "gpt-5.4-nano", family="cloud")
    ollama_has([tag("a:1b", "completion")] if on else None)
    cloud = listed(client)["gpt-5.4-nano"]
    assert (cloud["isInstalled"], cloud["family"]) == (False, "cloud")


# ── Votes ─────────────────────────────────────────────────

def test_votes_are_counted(client, db, ollama_has):
    a, b, c = add(db, "a:1b", "b:1b", "c:1b")
    db.add_all([m.ArenaBattle(model_a_id=x.id, model_b_id=y.id, prompt="p", winner=winner)
                for x, y, winner in ((a, b, "model_a"), (b, a, "model_b"), (a, b, "tie"), (a, b, "model_b"))])
    db.commit()
    ollama_has(None)
    votes = {name: model["votes"] for name, model in listed(client).items()}
    assert votes == {"a:1b": {"won": 2, "total": 4}, "b:1b": {"won": 1, "total": 4}, "c:1b": {"won": 0, "total": 0}}
