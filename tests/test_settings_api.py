"""Settings, the Arena and the guide, as their pages use them."""
import json

import pytest

from backend import models as m
from backend.scoring import llm_judge
from backend.services.task_info import LEAD_SCORE, SCORE_WORDS, SCORES_SHOWN

INVENTED = "sk-invented-key-for-tests"


@pytest.fixture()
def db(own_db):
    return own_db


def save(client, key, value):
    response = client.put(f"/api/settings/{key}", json={"value": value})
    assert response.status_code == 200
    return response


# ── Keys ──────────────────────────────────────────────────

def test_a_saved_key_never_leaves_the_server(client, db):
    saved = save(client, "openai_api_key", INVENTED)
    listed = client.get("/api/settings")
    assert INVENTED not in saved.text + listed.text
    assert listed.json() == [{"key": "openai_api_key", "value": None, "isSet": True}]
    assert llm_judge._decrypted_settings(db)["openai_api_key"] == INVENTED


def test_a_key_can_be_removed(client, db):
    save(client, "openai_api_key", INVENTED)
    save(client, "openai_api_key", "")
    assert client.get("/api/settings").json() == [{"key": "openai_api_key", "value": None, "isSet": False}]


def test_other_settings_are_sent(client, db):
    save(client, "judge_model", "gpt-5.4-nano")
    assert client.get("/api/settings").json() == [{"key": "judge_model", "value": "openai::gpt-5.4-nano", "isSet": True}]
    save(client, "allowed_eval_models", '{"openai": ["gpt-5.4"], "groq": ["groq-llama", "groq::new"]}')
    kept = {s["key"]: s["value"] for s in client.get("/api/settings").json()}
    assert json.loads(kept["allowed_eval_models"]) == {"openai": ["openai::gpt-5.4"], "groq": ["groq::llama", "groq::new"]}


# ── The judge, in plain words ─────────────────────────────

def test_why_there_is_no_judge_reads_plainly(client, db):
    from backend.services import eval_runner, run_sheet
    save(client, "judge_model", "gpt-5.4")
    ready, why = eval_runner._judge_ready(db, "summarization")
    assert (ready, why) == (False, "The judge, gpt-5.4, could not be asked. There is no OpenAI key yet. You can add one in Settings.")
    # What earlier versions kept with a run reads the same way.
    old = "Judge model 'gpt-5.4' is not ready, so judge metrics will be skipped for this run."
    run = m.EvalRun(status="completed", config_json={"judgeSkipped": True, "judgeSkipReason": old})
    assert run_sheet._notes(run, [], set(), 0) == ["There are no judge scores. The judge, gpt-5.4, was not ready."]


# ── The Arena ─────────────────────────────────────────────

@pytest.fixture()
def arena(client, db, monkeypatch):
    """Two models that write, one that finds text, one that is gone, and a cloud model."""
    rows = {name: m.Model(name=name, family=family) for name, family in [
        ("a:1b", "llama"), ("b:1b", "llama"), ("all-minilm:latest", "bert"), ("gone:1b", "llama"), ("gpt-5.4-nano", "cloud")]}
    db.add_all(rows.values())
    db.commit()
    state = {"tags": [{"name": n, "capabilities": [c]} for n, c in [
        ("a:1b", "completion"), ("b:1b", "completion"), ("all-minilm:latest", "embedding")]], "broken": ""}

    async def list_models():
        return state["tags"]

    async def generate(_db, name, prompt):
        return {"ok": False, "error": f"{name} fell over"} if name == state["broken"] else {"ok": True, "response": f"about {prompt}"}
    monkeypatch.setattr("backend.routers.arena.list_models", list_models)
    monkeypatch.setattr("backend.routers.arena.async_generate_model_output", generate)
    return rows, state


def offered(client):
    return [x["name"] for x in client.get("/api/arena/models").json()]


def test_the_arena_offers_models_that_can_answer(client, arena):
    assert offered(client) == ["a:1b", "b:1b"]
    save(client, "openai_api_key", INVENTED)
    assert offered(client) == ["a:1b", "b:1b", "gpt-5.4-nano"]


def test_a_random_pair_is_one_the_arena_offers(client, arena):
    for _ in range(12):
        pair = client.get("/api/arena/matchup").json()
        assert {pair["modelA"]["name"], pair["modelB"]["name"]} == {"a:1b", "b:1b"}


@pytest.mark.parametrize("other", ["all-minilm:latest", "gone:1b", "gpt-5.4-nano", "a:1b"])
def test_a_chosen_pair_must_be_able_to_answer(client, arena, other):
    rows, _ = arena
    refused = client.get("/api/arena/matchup", params={"model_a_id": rows["a:1b"].id, "model_b_id": rows[other].id})
    assert refused.status_code == 400
    assert refused.json()["detail"] == "Choose two different models that can answer now."


def test_an_answer_that_failed_says_so(client, arena):
    rows, state = arena
    state["broken"] = "b:1b"
    pair = client.get("/api/arena/matchup", params={"model_a_id": rows["a:1b"].id, "model_b_id": rows["b:1b"].id, "prompt": "tea"}).json()
    said = {pair[f"model{x}"]["name"]: (pair[f"output{x}"], pair[f"problem{x}"]) for x in "AB"}
    assert said == {"a:1b": ("about tea", None), "b:1b": ("", "b:1b fell over")}


def test_a_chosen_pair_comes_in_any_order(client, arena):
    """Otherwise whoever chose the two would know which answer is whose."""
    rows, _ = arena
    first = {client.get("/api/arena/matchup", params={"model_a_id": rows["a:1b"].id, "model_b_id": rows["b:1b"].id}).json()["modelA"]["name"]
             for _ in range(40)}
    assert first == {"a:1b", "b:1b"}


# ── The guide ─────────────────────────────────────────────

def test_the_guide_has_every_score_under_its_name(client, db):
    scores = {s["key"]: s for s in client.get("/api/guide").json()}
    shown = {key for keys in SCORES_SHOWN.values() for key in keys} | set(LEAD_SCORE.values())
    assert shown == set(scores)
    assert (scores["bleu"]["label"], scores["bleu"]["help"]) == SCORE_WORDS["bleu"]
    assert scores["bleu"]["tasks"] == ["translation"]


# ── What stays on this computer ───────────────────────────

@pytest.mark.parametrize("name,provider", [
    ("gpt-oss:20b", None), ("claude-like:7b", None), ("grok-1:latest", None), ("gpt-5.4-nano", "openai"), ("groq-llama-3.1-8b", "groq")])
def test_a_judge_saved_by_an_earlier_version_keeps_its_company(client, name, provider):
    save(client, "judge_model", name)
    assert client.get("/api/eval-runs/facts").json()["judge"]["provider"] == provider


@pytest.mark.parametrize("name", ["gpt-oss:20b", "gpt-oss", "claude-like", "openrouter/birch:free"])
def test_a_local_model_never_goes_to_a_company_with_a_similar_name(client, db, monkeypatch, name):
    """Every way to ask a model: in a run, in the Arena, and as a judge."""
    import asyncio
    from backend.services import generate, ollama, providers
    save(client, "openai_api_key", INVENTED)
    save(client, "openrouter_api_key", INVENTED)
    asked = []
    async def here(model, *_, **__):
        asked.append(model)
        return generate.Reply("answered", text="yes") if len(asked) == 1 else {"ok": True, "response": "yes"}
    monkeypatch.setattr(generate, "_ask_local", here)
    monkeypatch.setattr(ollama, "generate", here)
    monkeypatch.setattr(generate, "_ask_cloud", lambda *_: pytest.fail("it left this computer"))
    ref = providers.ref_of(name, "llama")
    assert asyncio.run(generate.ask(db, ref, "Q")).text == "yes"
    assert asyncio.run(llm_judge.async_generate_model_output(db, ref, "Q"))["response"] == "yes"
    assert asked == [name, name]
    assert "localhost" in str(llm_judge.get_model_client(db, ref)[0].base_url)


def test_a_local_judge_never_gets_the_key_of_a_company(client, db):
    save(client, "openai_api_key", INVENTED)
    judge = llm_judge.get_model_client(db, "qwen3:1.7b")[0]
    assert judge.api_key == "ollama" and "localhost" in str(judge.base_url)


@pytest.mark.parametrize("written,read", [
    ("127.0.0.1:11434", "http://127.0.0.1:11434"), ("0.0.0.0:11434", "http://127.0.0.1:11434"), ("http://0.0.0.0:11434/", "http://127.0.0.1:11434"),
    ("https://box.local", "https://box.local"), ("", "http://localhost:11434")])
def test_the_address_of_ollama_can_be_written_as_ollama_does(client, db, monkeypatch, written, read):
    from backend.services import ollama
    monkeypatch.setenv("OLLAMA_HOST", written)
    monkeypatch.setattr(ollama, "_cached_host", None)
    assert ollama.get_ollama_base() == read
    monkeypatch.setattr(ollama, "_cached_host", None)

