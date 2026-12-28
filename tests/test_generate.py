import json

import httpx
import pytest

from backend.services import generate
from backend.services.dataset_seeder import SUMMARIZATION_ITEMS
from backend.services.generate import Settings, ask, build_prompt

pytestmark = pytest.mark.asyncio


class FakeOllama:
    """Speaks Ollama's HTTP API. `replies` are used in turn; the last one repeats."""

    def __init__(self, *replies, capabilities=("completion",), digest="digest-1", context_length=32768):
        self.replies = list(replies) or [chat("4")]
        self.capabilities, self.digest, self.context_length = capabilities, digest, context_length
        self.asked, self.tag_reads = [], 0

    def __call__(self, request):
        if request.url.path == "/api/tags":
            self.tag_reads += 1
            return httpx.Response(200, json={"models": [{
                "name": "local:1b", "digest": self.digest, "capabilities": list(self.capabilities),
                "details": {"context_length": self.context_length}}]})
        assert request.url.path == "/api/chat"
        self.asked.append(json.loads(request.content))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)


def chat(text, thinking=None, done_reason="stop"):
    return {
        "message": {"role": "assistant", "content": text, **({"thinking": thinking} if thinking else {})},
        "done": True, "done_reason": done_reason, "prompt_eval_count": 12, "eval_count": 50,
        "eval_duration": 1_000_000_000, "total_duration": 2_000_000_000, "load_duration": 500_000_000,
    }


@pytest.fixture()
def ollama(db, monkeypatch):
    from backend import models as db_models
    db.query(db_models.ResponseCache).delete()
    db.commit()

    def install(*replies, **kwargs):
        fake = FakeOllama(*replies, **kwargs)
        monkeypatch.setattr(generate, "_transport", httpx.MockTransport(fake))
        generate.forget_models()
        return fake
    monkeypatch.setattr(generate, "RETRY_WAIT_S", 0)
    yield install
    generate.forget_models()


class FakeOpenAI:
    """The real OpenAI client over a fake connection, refusing the settings it is told to."""

    def __init__(self, monkeypatch, refuses=(), body=None, status=None):
        from openai import OpenAI
        self.sent, self.refuses, self.status = [], refuses, status
        self.body = body or {}
        client = OpenAI(api_key="test", base_url="https://cloud.test/v1", max_retries=0,
                        http_client=httpx.Client(transport=httpx.MockTransport(self)))
        monkeypatch.setattr(generate, "get_model_client", lambda db, name: (client, name, None, None))
        monkeypatch.setattr(generate, "RETRY_WAIT_S", 0)
        generate.forget_models()

    def __call__(self, request):
        sent = json.loads(request.content)
        self.sent.append(sent)
        if self.status:
            return httpx.Response(self.status, json={"error": {"message": "nope"}})
        for name in self.refuses:
            if name in sent:
                return httpx.Response(400, json={"error": {
                    "message": f"Unsupported value: '{name}' is not supported with this model.", "param": name}})
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": self.body.get("finish", "stop"),
                         "message": {"role": "assistant", "content": self.body.get("text", "4")}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30,
                      "completion_tokens_details": {"reasoning_tokens": self.body.get("reasoning", 0)}}})


# ── The prompt ────────────────────────────────────────────

async def test_rag_prompt_contains_document():
    assert build_prompt("rag", "Capital?", "Paris is the capital.") == (
        "Use only this document to answer.\n\nDocument:\nParis is the capital.\n\nQuestion: Capital?")


async def test_summary_prompt_asks():
    assert build_prompt("summarization", "Text.", None) == "Summarise this in one or two sentences.\n\nText."


@pytest.mark.parametrize("question", [
    "Summarize: Text.", "Text.\n\nGive a short summary.", "TL;DR this: Text.", "word " * 200 + "tldr"])
async def test_question_that_asks_is_left_alone(question):
    assert build_prompt("summarization", question, None) == question


async def test_an_article_about_a_summary_is_still_asked_about():
    article = "word " * 100 + "The summary was published. " + "word " * 100
    assert build_prompt("summarization", article, None).startswith("Summarise this")


async def test_no_built_in_article_already_asks():
    for item in SUMMARIZATION_ITEMS:
        assert build_prompt("summarization", item["input"], None) != item["input"]


async def test_other_prompts_are_unchanged():
    assert build_prompt("reasoning", "2+2?", None) == "2+2?"
    assert build_prompt("code", "Write add", '{"tests": "assert add(1,2)==3"}') == "Write add"
    assert build_prompt("rag", "Capital?", None) == "Capital?"


# ── Local models ──────────────────────────────────────────

async def test_the_reply_is_read_in_full(db, ollama):
    fake = ollama(chat("It is 4"))
    r = await ask(db, "local:1b", "2+2?")
    assert (r.status, r.text, r.thinking, r.prompt_tokens, r.output_tokens) == ("answered", "It is 4", None, 12, 50)
    assert (r.tps, r.total_s, r.digest, r.error, r.from_cache) == (50.0, 2.0, "digest-1", None, False)
    sent = fake.asked[0]
    assert sent["messages"] == [{"role": "user", "content": "2+2?"}] and sent["stream"] is False
    assert {k: sent["options"][k] for k in ("temperature", "seed", "num_predict")} == {
        "temperature": 0, "seed": 1, "num_predict": 2048}


async def test_length_means_cut_off(db, ollama):
    ollama(chat("The answer is", done_reason="length"))
    r = await ask(db, "local:1b", "2+2?")
    assert (r.status, r.text) == ("cut_off", "The answer is")


async def test_empty_after_thinking_is_cut_off(db, ollama):
    ollama(chat("", thinking="Let me think", done_reason="length"), capabilities=("completion", "thinking"))
    r = await ask(db, "local:1b", "2+2?")
    assert (r.status, r.text, r.thinking) == ("cut_off", "", "Let me think")


async def test_think_false_only_when_supported(db, ollama):
    fake = ollama(capabilities=("completion",))
    await ask(db, "local:1b", "2+2?")
    assert "think" not in fake.asked[0]
    fake = ollama(capabilities=("completion", "thinking"), digest="other")
    await ask(db, "local:1b", "2+2?")
    assert fake.asked[0]["think"] is False


async def test_a_model_that_always_thinks_gets_more_room_and_is_recorded(db, ollama):
    fake = ollama(chat("", thinking="Hmm", done_reason="length"), chat("4", thinking="Hmm"),
                  capabilities=("completion", "thinking"))
    r = await ask(db, "local:1b", "2+2?")
    assert (r.status, r.text) == ("answered", "4")
    assert r.settings_used["always_thinks"] is True and r.settings_used["max_tokens"] == 8192
    assert [a["options"]["num_predict"] for a in fake.asked] == [2048, 8192]
    await ask(db, "local:1b", "3+3?")
    assert fake.asked[-1]["options"]["num_predict"] == 8192 and len(fake.asked) == 3


async def test_thinking_written_into_the_answer_is_taken_out(db, ollama):
    ollama(chat("<think>\nMaybe 5?\n</think>\n\nIt is 4"))
    r = await ask(db, "local:1b", "2+2?")
    assert (r.text, r.thinking) == ("It is 4", "Maybe 5?")
    assert r.settings_used["always_thinks"] is True


async def test_there_is_room_for_the_prompt_and_the_answer(db, ollama):
    fake = ollama()
    await ask(db, "local:1b", "short")
    r = await ask(db, "local:1b", "long " * 3000)
    assert [a["options"]["num_ctx"] for a in fake.asked] == [4096, 8192]
    assert r.settings_used["context"] == 8192
    fake = ollama(context_length=2048, digest="small")
    await ask(db, "local:1b", "long " * 3000)
    assert fake.asked[0]["options"]["num_ctx"] == 2048


async def test_models_are_read_once(db, ollama):
    fake = ollama()
    for n in range(3):
        await ask(db, "local:1b", f"{n}+1?")
    assert fake.tag_reads == 1


async def test_one_retry_then_failed(db, ollama):
    fake = ollama(httpx.ConnectError("refused"))
    r = await ask(db, "local:1b", "2+2?")
    assert r.status == "failed" and "refused" in r.error and r.text == ""
    assert len(fake.asked) == 2


async def test_a_retry_can_succeed(db, ollama):
    ollama(httpx.Response(500, json={"error": "runner crashed"}), chat("4"))
    assert (await ask(db, "local:1b", "2+2?")).status == "answered"


async def test_a_missing_model_is_not_asked_twice(db, ollama):
    fake = ollama(httpx.Response(404, json={"error": "model 'local:1b' not found"}))
    r = await ask(db, "local:1b", "2+2?")
    assert r.status == "failed" and "not found" in r.error and len(fake.asked) == 1


async def test_perplexity_is_worked_out_from_the_reply(db, ollama):
    fake = ollama({**chat("4"), "logprobs": [{"token": "4", "logprob": -0.5}, {"token": ".", "logprob": -1.5}]})
    r = await ask(db, "local:1b", "2+2?")
    assert r.perplexity == pytest.approx(2.71828, abs=1e-4) and fake.asked[0]["logprobs"] is True


# ── Embeddings ────────────────────────────────────────────

async def test_embeddings_leave_loading_out_of_the_speed(db, monkeypatch):
    asked = []

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "emb:1", "digest": "e1"}]})
        asked.append((request.url.path, json.loads(request.content)))
        return httpx.Response(200, json={"embeddings": [[1.0], [0.5]], "total_duration": 23_000_000_000, "load_duration": 22_000_000_000})

    monkeypatch.setattr(generate, "_transport", httpx.MockTransport(handler))
    generate.forget_models()
    got = await generate.embed(db, "emb:1", ["a", "b"])
    assert (got.vectors, got.seconds, got.digest, got.error) == ([[1.0], [0.5]], 1.0, "e1", None)
    assert asked == [("/api/embed", {"model": "emb:1", "input": ["a", "b"]})]
    generate.forget_models()


async def test_embedding_errors_are_reported(db, ollama, monkeypatch):
    monkeypatch.setattr(generate, "_transport", httpx.MockTransport(
        lambda request: httpx.Response(500, json={"error": "this model does not support embeddings"})))
    got = await generate.embed(db, "emb:1", ["a"])
    assert got.vectors == [] and "does not support" in got.error


# ── Saved answers ─────────────────────────────────────────

async def test_same_question_is_not_asked_twice(db, ollama):
    fake = ollama(chat("4", thinking="Hm"))
    first, second = await ask(db, "local:1b", "2+2?"), await ask(db, "local:1b", "2+2?")
    assert len(fake.asked) == 1 and second.from_cache and not first.from_cache
    assert (second.text, second.thinking, second.tps, second.settings_used) == (
        first.text, first.thinking, first.tps, first.settings_used)


async def test_new_digest_misses_cache(db, ollama):
    ollama(chat("old"))
    await ask(db, "local:1b", "2+2?")
    ollama(chat("new"), digest="digest-2")
    assert (await ask(db, "local:1b", "2+2?")).text == "new"


async def test_other_settings_miss_cache(db, ollama):
    fake = ollama()
    await ask(db, "local:1b", "2+2?")
    await ask(db, "local:1b", "2+2?", Settings(seed=2, temperature=0.85))
    assert len(fake.asked) == 2 and fake.asked[1]["options"]["seed"] == 2


async def test_failures_are_not_saved(db, ollama):
    ollama(httpx.ConnectError("down"))
    await ask(db, "local:1b", "2+2?")
    ollama(chat("4"))
    assert (await ask(db, "local:1b", "2+2?")).status == "answered"


# ── Cloud models ──────────────────────────────────────────

async def test_same_settings_for_local_and_cloud(db, ollama, monkeypatch):
    local = ollama()
    await ask(db, "local:1b", "2+2?")
    cloud = FakeOpenAI(monkeypatch)
    r = await ask(db, "openai::gpt-test", "2+2?")
    sent, options = cloud.sent[0], local.asked[0]["options"]
    assert (sent["temperature"], sent["seed"], sent["max_tokens"]) == (
        options["temperature"], options["seed"], options["num_predict"])
    assert sent["messages"] == local.asked[0]["messages"]
    assert (r.status, r.text, r.prompt_tokens, r.output_tokens, r.refused, r.digest) == ("answered", "4", 10, 20, [], None)
    assert r.tps > 0


async def test_refused_temperature_is_recorded(db, monkeypatch):
    cloud = FakeOpenAI(monkeypatch, refuses=("temperature",))
    r = await ask(db, "openai::gpt-test-refuses", "2+2?")
    assert r.status == "answered" and r.refused == ["temperature"]
    assert "temperature" not in cloud.sent[1] and cloud.sent[1]["seed"] == 1
    assert r.settings_used["temperature"] is None and r.settings_used["seed"] == 1


async def test_a_refusal_is_remembered(db, monkeypatch):
    cloud = FakeOpenAI(monkeypatch, refuses=("max_tokens", "temperature", "seed", "reasoning_effort"))
    await ask(db, "openai::gpt-test-strict", "2+2?")
    asked = len(cloud.sent)
    r = await ask(db, "openai::gpt-test-strict", "3+3?")
    assert len(cloud.sent) == asked + 1
    assert cloud.sent[-1]["max_completion_tokens"] == 2048
    # It never thought, so its refusal to "not think" is no news.
    assert sorted(r.refused) == ["seed", "temperature"]


async def test_cloud_cut_off_and_thinking(db, monkeypatch):
    cloud = FakeOpenAI(monkeypatch, body={"finish": "length", "text": "", "reasoning": 2048})
    r = await ask(db, "openai::gpt-test-thinks", "2+2?")
    assert r.status == "cut_off" and r.settings_used["always_thinks"] is True
    assert [s["max_tokens"] for s in cloud.sent] == [2048, 8192]


async def test_cloud_answers_are_not_reused(db, monkeypatch):
    cloud = FakeOpenAI(monkeypatch)
    await ask(db, "openai::gpt-test-fresh", "2+2?")
    assert not (await ask(db, "openai::gpt-test-fresh", "2+2?")).from_cache
    assert len(cloud.sent) == 2


async def test_a_rejected_key_is_not_retried(db, monkeypatch):
    cloud = FakeOpenAI(monkeypatch, status=401)
    r = await ask(db, "openai::gpt-test-key", "2+2?")
    assert r.status == "failed" and len(cloud.sent) == 1 and generate.is_permanent_error(r.error)


async def test_no_client_is_a_failure_with_a_reason(db, monkeypatch):
    monkeypatch.setattr(generate, "get_model_client", lambda db, name: (None, name, None, "SDK missing"))
    r = await ask(db, "anthropic::claude-test", "2+2?")
    assert (r.status, r.error) == ("failed", "SDK missing")


async def test_anthropic_refusals_and_thinking(db, monkeypatch):
    from anthropic import Anthropic
    sent = []

    def handler(request):
        body = json.loads(request.content)
        sent.append(body)
        if "temperature" in body:
            return httpx.Response(400, json={"error": {"type": "invalid_request_error", "message": "`temperature` is deprecated for this model."}})
        if body.get("thinking", {}).get("type") == "disabled":
            return httpx.Response(400, json={"error": {"type": "invalid_request_error", "message": '"thinking.type.disabled" is not supported for this model.'}})
        return httpx.Response(200, json={
            "id": "m", "type": "message", "role": "assistant", "model": "claude-test", "stop_reason": "end_turn", "stop_sequence": None,
            "content": [{"type": "thinking", "thinking": "", "signature": "s"}, {"type": "text", "text": "It is 4"}],
            "usage": {"input_tokens": 7, "output_tokens": 9}})

    client = Anthropic(api_key="test", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(generate, "get_model_client", lambda db, name: (None, name, client, None))
    r = await ask(db, "anthropic::claude-test-new", "2+2?")
    assert (r.status, r.text, r.prompt_tokens, r.output_tokens) == ("answered", "It is 4", 7, 9)
    assert sorted(r.refused) == ["seed", "temperature", "thinking off"]
    assert r.settings_used["always_thinks"] is True
    assert "seed" not in sent[0]
