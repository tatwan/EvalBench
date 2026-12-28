"""
Ask any model, local or cloud, under the same rules.

Same prompt, temperature, seed and room for the answer. What was really used is
kept with the reply, because some models refuse a setting or always think first.
"""
import asyncio
import hashlib
import json
import math
import re
import time
from dataclasses import asdict, dataclass, field, replace
from typing import Any, Literal

import httpx
from sqlalchemy.orm import Session

from backend.models import ResponseCache
from backend.scoring.llm_judge import get_model_client
from backend.services import providers
from backend.services.ollama import get_ollama_base
from backend.services.provider_chat import send_chat

PROMPT_VERSION = 2        # raise it when build_prompt changes; answers under different versions do not compare
SUMMARY_REQUEST = "Summarise this in one or two sentences."
THINKING_ROOM = 8192      # tokens for a model that cannot stop thinking
SMALLEST_CONTEXT = 4096
RETRY_WAIT_S = 1.0
_TIMEOUT = httpx.Timeout(30.0, read=1800.0)  # a slow model may need many minutes

_transport: httpx.AsyncBaseTransport | None = None  # replaced in tests
_local_models: dict[str, dict] | None = None
_always_thinks: set[tuple[str, str | None]] = set()


@dataclass(frozen=True)
class Settings:
    temperature: float = 0
    seed: int = 1
    max_tokens: int = 2048
    thinking: bool = False


@dataclass
class Reply:
    status: Literal["answered", "failed", "cut_off"]
    text: str = ""
    thinking: str | None = None
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    tps: float | None = None
    total_s: float = 0.0
    settings_used: dict = field(default_factory=dict)
    refused: list[str] = field(default_factory=list)
    digest: str | None = None
    error: str | None = None
    from_cache: bool = False
    load_s: float | None = None
    perplexity: float | None = None


@dataclass
class Embedded:
    vectors: list[list[float]] = field(default_factory=list)
    seconds: float = 0.0  # without the time to load the model
    digest: str | None = None
    error: str | None = None


_ASKS_FOR_A_SUMMARY = re.compile(r"summar|tl;?dr", re.I)


def _asks_for_a_summary(question: str) -> bool:
    """Looks only where an instruction would be: an article may well mention a summary."""
    return any(_ASKS_FOR_A_SUMMARY.search(part) for part in (question[:200], question[-200:]))


def build_prompt(task_type: str, question: str, context: str | None) -> str:
    if task_type == "summarization" and not _asks_for_a_summary(question):
        return f"{SUMMARY_REQUEST}\n\n{question}"
    if task_type == "rag" and context:
        return f"Use only this document to answer.\n\nDocument:\n{context}\n\nQuestion: {question}"
    return question


def is_permanent_error(message: str | None) -> bool:
    """Asking again will not help: the key, the account or the model is the problem."""
    text = (message or "").lower()
    if providers.passes_by_itself(text) and "insufficient_quota" not in text:
        return False
    return any(marker in text for marker in (
        "incorrect api key", "invalid api key", "api key not valid", "authentication", "unauthorized", "forbidden",
        "permission denied", "quota", "billing", "credit", "error code: 402", "token was rejected", "error code: 401", "error code: 403",
        "error code: 404", "model not found", "not found, try pulling", "does not exist",
    )) or bool(re.search(r"model '.*' not found", text))


# ── Local models ──────────────────────────────────────────

def _http() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=get_ollama_base(), timeout=_TIMEOUT, transport=_transport)


def forget_models() -> None:
    """Call at the start of a run, so versions and abilities are read again."""
    global _local_models
    _local_models = None
    _always_thinks.clear()


async def _local_model(name: str) -> dict:
    global _local_models
    if _local_models is None:
        try:
            async with _http() as http:
                response = await http.get("/api/tags")
                response.raise_for_status()
                _local_models = {m["name"]: m for m in response.json().get("models", [])}
        except (httpx.HTTPError, ValueError):
            return {}  # asking the model will say what is wrong
    return _local_models.get(name) or _local_models.get(f"{name}:latest") or {}


def _room(prompt: str, max_tokens: int, largest: int | None) -> int:
    """
    The window for prompt and answer together. Left to its default, Ollama may give
    4,096 for both and drop the start of a long document without saying so.
    """
    needed = len(prompt.encode()) // 3 + max_tokens + 256
    context = SMALLEST_CONTEXT
    while context < needed:
        context *= 2
    return min(context, largest) if largest else context


def _read(response: httpx.Response) -> dict:
    if response.is_error:
        try:
            message = response.json()["error"]
        except (ValueError, KeyError, TypeError):
            message = f"Ollama answered with error {response.status_code}."
        raise RuntimeError(message)
    return response.json()


def _perplexity(logprobs: Any) -> float | None:
    values = [t["logprob"] for t in logprobs or [] if isinstance(t, dict) and isinstance(t.get("logprob"), (int, float))]
    try:
        return math.exp(-sum(values) / len(values)) if values else None
    except OverflowError:
        return None


_THINK_TAGS = re.compile(r"\A\s*<think>(.*?)(?:</think>|\Z)", re.S)


async def _ask_local(name: str, prompt: str, settings: Settings) -> Reply:
    model = await _local_model(name)
    context = _room(prompt, settings.max_tokens, (model.get("details") or {}).get("context_length"))
    body: dict[str, Any] = {
        "model": name, "messages": [{"role": "user", "content": prompt}], "stream": False, "logprobs": True,
        "options": {"temperature": settings.temperature, "seed": settings.seed,
                    "num_predict": settings.max_tokens, "num_ctx": context},
    }
    if "thinking" in (model.get("capabilities") or []):
        body["think"] = settings.thinking
    async with _http() as http:
        response = await http.post("/api/chat", json=body)
    data = _read(response)
    text, thinking = data["message"].get("content") or "", data["message"].get("thinking") or None
    tagged = _THINK_TAGS.match(text)
    if tagged:
        text = text[tagged.end():]
        thinking = "\n".join(filter(None, [thinking, tagged[1].strip()])) or None
    seconds = (data.get("eval_duration") or 0) / 1e9
    return Reply(
        status="cut_off" if data.get("done_reason") == "length" else "answered",
        text=text.strip(), thinking=thinking, prompt_tokens=data.get("prompt_eval_count"),
        output_tokens=data.get("eval_count"), tps=(data.get("eval_count") or 0) / seconds if seconds else None,
        total_s=(data.get("total_duration") or 0) / 1e9, load_s=(data.get("load_duration") or 0) / 1e9,
        perplexity=_perplexity(data.get("logprobs")),
        settings_used={**asdict(settings), "context": context, "always_thinks": bool(thinking) and not settings.thinking},
    )


# ── Cloud models ──────────────────────────────────────────

async def _ask_cloud(db: Session, name: str, prompt: str, settings: Settings) -> Reply:
    client, model, anthropic_client, problem = get_model_client(db, name)
    if problem or not (client or anthropic_client):
        return Reply("failed", error=problem or "This model is not set up in Settings.")
    started = time.perf_counter()
    answer = await asyncio.to_thread(
        send_chat, client, anthropic_client, model=model or name, prompt=prompt, max_tokens=settings.max_tokens,
        temperature=settings.temperature, seed=settings.seed, thinking_off=not settings.thinking)
    seconds = time.perf_counter() - started
    used = {**asdict(settings), "always_thinks": answer.thought and not settings.thinking}
    for setting in ("temperature", "seed"):
        if setting in answer.refused:
            used[setting] = None
    return Reply(
        status="cut_off" if answer.cut_off else "answered", text=answer.text, thinking=answer.thinking,
        prompt_tokens=answer.prompt_tokens, output_tokens=answer.output_tokens,
        tps=answer.output_tokens / seconds if answer.output_tokens and seconds else None,
        total_s=seconds, settings_used=used, refused=answer.refused,
    )


# ── Asking ────────────────────────────────────────────────

async def _ask_with_retry(db: Session, name: str, local: bool, prompt: str, settings: Settings) -> Reply:
    for last_try in (False, True):
        try:
            if local:
                return await _ask_local(name, prompt, settings)
            return await _ask_cloud(db, name, prompt, settings)
        except Exception as error:
            message = providers.without_keys(str(error)) or type(error).__name__
            if last_try or is_permanent_error(message):
                return Reply("failed", error=message, settings_used=asdict(settings))
            await asyncio.sleep(RETRY_WAIT_S)
    raise AssertionError("unreachable")


async def ask(db: Session, model_name: str, prompt: str, settings: Settings = Settings()) -> Reply:
    local = providers.split(model_name)[0] == "ollama"
    digest = (await _local_model(model_name)).get("digest") if local else None

    # Reuse needs an exact model version. A cloud name can change what it points to.
    key = None
    if digest:
        key = hashlib.sha256(json.dumps([model_name, digest, prompt, asdict(settings)]).encode()).hexdigest()
        saved = db.query(ResponseCache).filter_by(key=key).first()
        if saved:
            reply = Reply(**{**json.loads(saved.response), "from_cache": True})
            if reply.settings_used.get("always_thinks"):
                _always_thinks.add((model_name, digest))
            return reply

    roomy = replace(settings, max_tokens=max(settings.max_tokens, THINKING_ROOM))
    known_thinker = (model_name, digest) in _always_thinks
    reply = await _ask_with_retry(db, model_name, local, prompt, roomy if known_thinker else settings)
    if reply.settings_used.get("always_thinks") and not known_thinker:
        _always_thinks.add((model_name, digest))
        if reply.status == "cut_off":
            reply = await _ask_with_retry(db, model_name, local, prompt, roomy)

    reply.digest = digest
    if key and reply.status != "failed":
        db.merge(ResponseCache(key=key, response=json.dumps(asdict(reply))))
        db.commit()
    return reply


# ── Embeddings ────────────────────────────────────────────

async def embed(db: Session, model_name: str, texts: list[str]) -> Embedded:
    """All the texts in one request. Retried once, like a question."""
    local = providers.split(model_name)[0] == "ollama"
    digest = (await _local_model(model_name)).get("digest") if local else None
    for last_try in (False, True):
        try:
            if local:
                async with _http() as http:
                    data = _read(await http.post("/api/embed", json={"model": model_name, "input": texts}))
                vectors = data["embeddings"]
                seconds = ((data.get("total_duration") or 0) - (data.get("load_duration") or 0)) / 1e9
            else:
                vectors, seconds = await _embed_cloud(db, model_name, texts)
            if len(vectors) != len(texts):
                raise RuntimeError("The model did not return a vector for every text.")
            return Embedded(vectors, seconds, digest)
        except Exception as error:
            message = providers.without_keys(str(error)) or type(error).__name__
            if last_try or is_permanent_error(message):
                return Embedded(digest=digest, error=message)
            await asyncio.sleep(RETRY_WAIT_S)
    raise AssertionError("unreachable")


async def _embed_cloud(db: Session, name: str, texts: list[str]) -> tuple[list[list[float]], float]:
    client, model, _, problem = get_model_client(db, name)
    if problem or not client:
        raise RuntimeError(problem or "This provider has no embeddings here.")
    started = time.perf_counter()
    # What this company needs beside the usual, such as OpenRouter's privacy.
    response = await asyncio.to_thread(client.embeddings.create, model=model or name, input=texts, extra_body=getattr(client, "extra_body", None))
    return [d.embedding for d in response.data], time.perf_counter() - started
