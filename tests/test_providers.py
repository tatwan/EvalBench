"""Which company a model belongs to, whether a key works, and which models it offers. Every company here is a stand-in."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from backend.models import Setting
from backend.services import providers as p

KEYS = {name: f"invented-{name}-key-1234567890" for name in p.PROVIDERS}


@pytest.fixture()
def db(own_db):
    return own_db


class Net:
    """Answers for every company, and keeps what was asked."""
    def __init__(self):
        self.asked, self.answers = [], {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request)
        for part, answer in self.answers.items():
            if part in str(request.url):
                answer = answer(request) if callable(answer) else answer
                if isinstance(answer, Exception):
                    raise answer
                return httpx.Response(answer[0], json=answer[1])
        raise httpx.ConnectError("no such address")


@pytest.fixture()
def net(monkeypatch):
    found = Net()
    monkeypatch.setattr(p, "_transport", httpx.MockTransport(found))
    return found


def key(db, provider, value=None):
    db.merge(Setting(key=f"{provider}_api_key", value=value or KEYS[provider]))
    db.commit()


OPENAI = {"data": [
    {"id": "new-writer-9", "created": 300}, {"id": "old-writer", "created": 100}, {"id": "mid-writer", "created": 200},
    {"id": "whisper-9", "created": 400}, {"id": "some-tts", "created": 400}, {"id": "text-embedding-9", "created": 50},
    {"id": "gone", "created": 500, "shutdown_date": "2020-01-01"}]}


# ── Whose model is it ─────────────────────────────────────

@pytest.mark.parametrize("ref,provider,name", [
    ("openai::new-writer-9", "openai", "new-writer-9"), ("openrouter::birch/writer:free", "openrouter", "birch/writer:free"),
    ("openai::ft:writer:me::x1", "openai", "ft:writer:me::x1"),
    ("gpt-oss:20b", "ollama", "gpt-oss:20b"), ("gpt-oss", "ollama", "gpt-oss"), ("claude-like", "ollama", "claude-like"),
    ("openrouter/birch:free", "ollama", "openrouter/birch:free"), ("nobody::x", "ollama", "nobody::x")])
def test_only_a_model_with_a_company_leaves_this_computer(ref, provider, name):
    assert p.split(ref) == (provider, name)


@pytest.mark.parametrize("name,ref", [
    ("gpt-5.4", "openai::gpt-5.4"), ("claude-x", "anthropic::claude-x"), ("gemini-x", "gemini::gemini-x"), ("grok-x", "grok::grok-x"),
    ("groq-llama-3", "groq::llama-3"), ("gpt-oss:20b", "gpt-oss:20b"), ("openai::new", "openai::new"), ("qwen3", "qwen3")])
def test_names_saved_by_earlier_versions_get_their_company(name, ref):
    assert p.from_before(name) == ref


def test_a_name_on_screen_has_no_prefix():
    assert p.shown("openrouter::birch/writer:free") == "birch/writer:free" and p.shown("qwen3:1.7b") == "qwen3:1.7b"


# ── The lists ─────────────────────────────────────────────

async def names(db, provider):
    found = await p.refresh(db, provider)
    assert found.state == "works", found.message
    return [m["id"] for m in found.models]


@pytest.mark.asyncio
async def test_openai_newest_first_and_only_suitable(db, net):
    key(db, "openai")
    net.answers["api.openai.com/v1/models"] = (200, OPENAI)
    found = await p.refresh(db, "openai")
    assert [m["id"] for m in found.models] == ["openai::new-writer-9", "openai::mid-writer", "openai::old-writer", "openai::text-embedding-9"]
    assert found.models[0]["capabilities"] == ["text"] and found.models[-1]["capabilities"] == ["embedding"]
    assert found.models[0]["created"] == 300 and found.read_at


@pytest.mark.asyncio
async def test_a_long_list_is_not_cut(db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, {"data": [{"id": f"writer-{n}", "created": n} for n in range(300)]})
    assert len(await names(db, "openai")) == 300


@pytest.mark.asyncio
async def test_anthropic_reads_every_page(db, net):
    key(db, "anthropic")
    def page(request):
        if "after_id=b" in str(request.url):
            return 200, {"data": [{"id": "c", "display_name": "C", "created_at": "2025-01-01T00:00:00Z"}], "has_more": False}
        return 200, {"data": [{"id": "a", "display_name": "A", "created_at": "2026-03-01T00:00:00Z"},
                              {"id": "b", "display_name": "B", "created_at": "2026-06-01T00:00:00Z"},
                              {"id": "r", "display_name": "R", "created_at": "2024-06-01T00:00:00Z", "lifecycle": "retired"}], "has_more": True, "last_id": "b"}
    net.answers["api.anthropic.com/v1/models"] = page
    assert await names(db, "anthropic") == ["anthropic::b", "anthropic::a", "anthropic::c"]


@pytest.mark.asyncio
async def test_gemini_pages_sorts_by_version_and_keeps_the_key_out_of_the_address(db, net):
    key(db, "gemini")
    def one(name, *methods):
        return {"name": f"models/{name}", "displayName": name, "supportedGenerationMethods": methods or ["generateContent"]}
    def page(request):
        if "pageToken=next" in str(request.url):
            return 200, {"models": [one("gemini-10-pro"), one("gemini-embedding-1", "embedContent")]}
        return 200, {"models": [one("gemini-2.5-pro"), one("gemini-3-pro"), one("gemini-3-pro-image"), one("video-1", "predict")], "nextPageToken": "next"}
    net.answers["generativelanguage.googleapis.com/v1beta/models"] = page
    assert await names(db, "gemini") == ["gemini::gemini-10-pro", "gemini::gemini-3-pro", "gemini::gemini-2.5-pro", "gemini::gemini-embedding-1"]
    assert all(KEYS["gemini"] not in str(r.url) and r.headers["x-goog-api-key"] == KEYS["gemini"] for r in net.asked)


@pytest.mark.asyncio
async def test_grok_checks_the_key_and_gives_prices(db, net):
    key(db, "grok")
    net.answers["/v1/api-key"] = (200, {"api_key_blocked": False, "api_key_disabled": False, "team_blocked": False})
    net.answers["/v1/language-models"] = (200, {"models": [
        {"id": "g1", "created": 1, "output_modalities": ["text"], "prompt_text_token_price": 20000, "completion_text_token_price": 100000},
        {"id": "g2", "created": 2, "output_modalities": ["image"]}]})
    found = await p.refresh(db, "grok")
    assert [(m["id"], m["price"]) for m in found.models] == [("grok::g1", [2.0, 10.0])]
    net.answers["/v1/api-key"] = (200, {"api_key_disabled": True})
    assert (await p.refresh(db, "grok")).state == "refused"


@pytest.mark.asyncio
async def test_openrouter_checks_the_key_first_and_gives_prices(db, net):
    key(db, "openrouter")
    net.answers["/api/v1/key"] = (200, {"data": {"limit_remaining": None}})
    net.answers["/api/v1/models"] = (200, {"data": [
        {"id": "birch/writer", "name": "Birch Writer", "created": 5, "pricing": {"prompt": "0.0000025", "completion": "0.00001"}, "architecture": {"output_modalities": ["text"]}},
        {"id": "cedar/chat:free", "name": "Cedar", "created": 9, "pricing": {"prompt": "0", "completion": "0"}, "architecture": {"output_modalities": ["text"]}},
        {"id": "any/router", "name": "Router", "created": 1, "pricing": {"prompt": "-1", "completion": "-1"}, "architecture": {"output_modalities": ["text"]}},
        {"id": "birch/writer:batch", "name": "Batch", "created": 9, "architecture": {"output_modalities": ["text"]}},
        {"id": "old/one", "name": "Old", "created": 9, "expiration_date": "2020-01-01", "architecture": {"output_modalities": ["text"]}},
        {"id": "pic/one", "name": "Pic", "created": 9, "architecture": {"output_modalities": ["image"]}}]})
    found = await p.refresh(db, "openrouter")
    assert [(m["id"], m["price"]) for m in found.models] == [
        ("openrouter::cedar/chat:free", [0, 0]), ("openrouter::birch/writer", [2.5, 10.0]), ("openrouter::any/router", None)]
    net.answers["/api/v1/key"] = (401, {"error": {"message": "User not found."}})
    assert (await p.refresh(db, "openrouter")).state == "refused"  # its list needs no key, so the list proves nothing


@pytest.mark.asyncio
async def test_groq(db, net):
    key(db, "groq")
    net.answers["api.groq.com"] = (200, {"data": [{"id": "a", "created": 1}, {"id": "b", "created": 2}, {"id": "whisper", "created": 3}, {"id": "off", "created": 4, "active": False}]})
    assert await names(db, "groq") == ["groq::b", "groq::a"]


# ── When it does not work ─────────────────────────────────

@pytest.mark.asyncio
@pytest.mark.parametrize("answer,state,words", [
    ((401, {"error": {"message": "Incorrect API key provided: invented-openai-key-1234567890.", "code": "invalid_api_key"}}), "refused", "OpenAI refused this key"),
    ((403, {"error": {"message": "Country not supported"}}), "not_allowed", "does not allow"),
    ((429, {"error": {"message": "x", "code": "credit_balance_exhausted", "type": "insufficient_quota"}}), "no_credit", "no credit"),
    ((429, {"error": {"message": "slow down", "code": "rate_limit_exceeded"}}), "busy", "too many"),
    ((503, {"error": {"message": "x"}}), "busy", "OpenAI has a problem"),
    (httpx.ConnectError("no"), "offline", "could not reach OpenAI"), (httpx.ReadTimeout("no"), "busy", "took too long"),
    ((200, ["odd"]), "other", "OpenAI")])
async def test_why_a_key_does_not_work(db, net, answer, state, words):
    key(db, "openai")
    net.answers["api.openai.com"] = answer
    found = await p.refresh(db, "openai")
    assert (found.state, found.models) == (state, []) and words in found.message
    assert KEYS["openai"] not in found.message + (found.said or "")


def test_a_wrong_key_can_come_as_error_400():
    for provider in ("gemini", "grok"):
        assert p.explain(provider, 400, {"error": {"message": "API key not valid. Please pass a valid API key."}}).kind == "refused"
        assert p.explain(provider, 400, {"error": "Incorrect API key provided"}).kind == "refused"


@pytest.mark.parametrize("provider,status,body,kind", [
    ("anthropic", 400, {"error": {"type": "invalid_request_error", "message": "Your credit balance is too low to access the API."}}, "no_credit"),
    ("anthropic", 402, {"error": {"type": "billing_error", "message": "x"}}, "no_credit"),
    ("openrouter", 402, {"error": {"code": 402, "message": "Insufficient credits"}}, "no_credit"),
    ("openrouter", 404, {"error": {"message": "No endpoints found matching your data policy"}}, "private"),
    ("openai", 404, {"error": {"message": "The model `x` does not exist", "code": "model_not_found"}}, "no_model"),
    ("openai", 404, {"error": {"message": "This is not a chat model"}}, "no_model"),
    ("openai", 400, {"error": {"message": "Bad value for top_p"}}, "other")])
def test_reasons(provider, status, body, kind):
    found = p.explain(provider, status, body)
    assert found.kind == kind and found.permanent == (kind not in ("busy", "offline", "other"))


@pytest.mark.asyncio
async def test_without_a_connection_the_last_good_list_stays(db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, OPENAI)
    before = await p.refresh(db, "openai")
    net.answers["api.openai.com"] = httpx.ConnectError("no")
    after = await p.refresh(db, "openai")
    assert (after.state, after.models, after.read_at) == ("offline", before.models, before.read_at)
    net.answers["api.openai.com"] = (401, {})
    assert (await p.refresh(db, "openai")).models == []  # these can no longer be used


@pytest.mark.asyncio
async def test_no_credit_is_remembered_because_a_free_check_cannot_see_it(db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, OPENAI)
    p.remember(db, "openai", p.explain("openai", 429, {"error": {"code": "credit_balance_exhausted"}}))
    found = await p.refresh(db, "openai")
    assert found.state == "no_credit" and found.models
    p.remember(db, "openai", None)
    assert p.known(db, "openai").state == "works"


# ── Read by itself ────────────────────────────────────────

@pytest.mark.asyncio
async def test_lists_are_read_by_themselves_when_old_and_not_otherwise(db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, OPENAI)
    assert {x.id: x.state for x in await p.everything(db)} == {**{x: "no_key" for x in p.PROVIDERS}, "openai": "works"}
    await p.everything(db)
    assert len(net.asked) == 1
    row = db.get(Setting, "model_list_openai")
    row.value = json.dumps({**json.loads(row.value), "read_at": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(), "tried_at": None})
    db.commit()
    await p.everything(db)
    assert len(net.asked) == 2


@pytest.mark.asyncio
async def test_a_company_that_does_not_answer_is_not_asked_at_every_look(db, net):
    key(db, "openai")
    await p.everything(db)
    await p.everything(db)
    assert len(net.asked) == 1


def test_a_new_key_forgets_what_was_known_of_the_old_one(client, db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, OPENAI)
    listed = client.get("/api/settings/providers").json()
    openai = next(x for x in listed if x["id"] == "openai")
    assert (openai["state"], openai["hasKey"], len(openai["models"])) == ("works", True, 4)
    client.put("/api/settings/openai_api_key", json={"value": "another-invented-key"})
    assert p.known(db, "openai").models == [] and p.known(db, "openai").state == "unchecked"
    checked = client.post("/api/settings/providers/openai/check").json()
    assert checked["state"] == "works" and net.asked[-1].headers["authorization"] == "Bearer another-invented-key"
    assert client.post("/api/settings/providers/nobody/check").status_code == 404


def test_what_is_kept_about_a_company_is_not_a_setting(client, db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, OPENAI)
    client.get("/api/settings/providers")
    assert [s["key"] for s in client.get("/api/settings").json()] == ["openai_api_key"]
    assert client.put("/api/settings/model_list_openai", json={"value": "x"}).status_code == 400
    db.get(Setting, "model_list_openai").value = ""  # as a copy for testing leaves it
    db.commit()
    assert p.known(db, "openai").state == "unchecked"


def test_the_openrouter_key_is_encrypted(client, db):
    client.put("/api/settings/openrouter_api_key", json={"value": KEYS["openrouter"]})
    assert db.get(Setting, "openrouter_api_key").value.startswith("enc:v1:")


@pytest.mark.parametrize("kept,wanted", [(None, "deny"), ("true", "deny"), ("false", None)])
def test_openrouter_is_told_not_to_keep_questions(db, kept, wanted):
    from backend.scoring.llm_judge import get_model_client
    key(db, "openrouter")
    if kept:
        db.add(Setting(key="openrouter_private", value=kept))
        db.commit()
    client, model, _, problem = get_model_client(db, "openrouter::birch/writer:free")
    assert model == "birch/writer:free" and problem is None and "openrouter.ai" in str(client.base_url)
    assert (getattr(client, "extra_body", None) or {}).get("provider", {}).get("data_collection") == wanted



@pytest.mark.parametrize("kept,wanted", [(None, {"provider": {"data_collection": "deny"}}), ("false", None)])
@pytest.mark.asyncio
async def test_openrouter_is_told_so_for_finding_text_too(db, monkeypatch, kept, wanted):
    from types import SimpleNamespace
    from openai.resources.embeddings import Embeddings
    from backend.services.generate import _embed_cloud
    key(db, "openrouter")
    if kept:
        db.add(Setting(key="openrouter_private", value=kept))
        db.commit()
    sent = {}
    monkeypatch.setattr(Embeddings, "create", lambda self, **more: sent.update(more) or SimpleNamespace(data=[SimpleNamespace(embedding=[1.0])]))
    assert (await _embed_cloud(db, "openrouter::birch/finder", ["a"]))[0] == [[1.0]]
    assert sent["model"] == "birch/finder" and sent.get("extra_body") == wanted


# ── Found by the review ───────────────────────────────────

RATE_GROQ = "Rate limit reached for model `x` on tokens per minute (TPM). Please try again in 2s. Need more tokens? Upgrade at https://console.groq.com/settings/billing"
RATE_GEMINI = "You exceeded your current quota, please check your plan and billing details. Please retry in 21s."


@pytest.mark.parametrize("provider,status,body,kind", [
    ("groq", 429, {"error": {"message": RATE_GROQ, "code": "rate_limit_exceeded"}}, "busy"),
    ("gemini", 429, [{"error": {"code": 429, "message": RATE_GEMINI, "status": "RESOURCE_EXHAUSTED"}}], "busy"),
    ("openai", 429, {"error": {"message": "You exceeded your current quota, please check your plan and billing details.", "code": "insufficient_quota"}}, "no_credit"),
    ("gemini", 400, [{"error": {"code": 400, "message": "API key not valid. Please pass a valid API key."}}], "refused"),
    ("grok", 429, {"error": "Your team has either used all available credits or reached its monthly spending limit."}, "no_credit"),
    ("grok", 403, {"error": "Your newly created team doesn't have any credits yet."}, "no_credit"),
    ("anthropic", 400, {"error": {"type": "invalid_request_error", "message": "You have reached your specified API usage limits."}}, "no_credit")])
def test_a_limit_for_a_minute_is_not_missing_credit(provider, status, body, kind):
    from backend.services.generate import is_permanent_error
    assert p.explain(provider, status, body).kind == kind
    if kind == "busy":
        assert not is_permanent_error(f"Error code: {status} - {body}")  # the other questions of a run go on


def test_a_slow_answer_is_not_a_missing_connection():
    class APITimeoutError(Exception):
        pass
    found = p.explain_error("openai", APITimeoutError("Request timed out."))
    assert "took too long" in found.message and not found.permanent


def test_what_an_old_key_showed_is_not_held_against_a_new_one(db):
    key(db, "openai", "old")
    refused = p.explain("openai", 401)
    key(db, "openai", "new")
    p.remember(db, "openai", refused, "old")
    assert p.known(db, "openai").state == "unchecked"
    p.remember(db, "openai", p.explain("openai", 403), "new")  # may be about one model only
    assert p.known(db, "openai").state == "unchecked"


@pytest.mark.asyncio
async def test_a_key_with_an_odd_character_is_never_sent(db, net):
    key(db, "openai", "sk-invented…")
    found = await p.refresh(db, "openai")
    assert found.state == "refused" and "Copy it again" in found.message and not net.asked


@pytest.mark.asyncio
async def test_models_that_cannot_chat_are_left_out(db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, {"data": [{"id": x, "created": 1} for x in ("a-pro", "a-pro-2026-01-02", "a-proud", "a")]})
    assert await names(db, "openai") == ["openai::a", "openai::a-proud"]


def test_checking_again_after_adding_credit(client, db, net):
    key(db, "openai")
    net.answers["api.openai.com"] = (200, OPENAI)
    p.remember(db, "openai", p.explain("openai", 402))
    assert client.post("/api/settings/providers/openai/check").json()["state"] == "no_credit"
    assert client.post("/api/settings/providers/openai/check?again=true").json()["state"] == "works"


def test_each_key_goes_only_to_its_own_company(db, monkeypatch):
    from backend.scoring.llm_judge import get_model_client
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://somewhere.else.test")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://somewhere.else.test")
    hosts = {"openai": "api.openai.com", "anthropic": "api.anthropic.com", "gemini": "generativelanguage.googleapis.com",
             "grok": "api.grok.com", "groq": "api.groq.com", "openrouter": "openrouter.ai"}
    for provider in p.PROVIDERS:
        key(db, provider)
        client, _, own, _ = get_model_client(db, f"{provider}::x")
        assert httpx.URL(str((client or own).base_url)).host == hosts[provider] and (client or own).api_key == KEYS[provider]
