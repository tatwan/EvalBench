"""
The companies that offer models in the cloud: whose a model is, whether a key works, and what it can use.

A cloud model is written with its company, as in "openai::name". Anything without a
company stays on this computer, whatever it is called. "::" cannot come from Ollama.

Nothing here costs money. A list, or facts about the key, is all that is asked for.
"""
import asyncio
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Literal

import httpx
from sqlalchemy.orm import Session

from backend.models import Setting
from backend.security import decrypt_value

logger = logging.getLogger(__name__)

SEPARATOR = "::"
FRESH_FOR = timedelta(hours=12)       # then a list is read again by itself
TRY_AGAIN_AFTER = timedelta(minutes=10)  # when the last try failed
_LIST = "model_list_"                 # settings of our own: what a company said last. Never sent as a setting
_TIMEOUT = httpx.Timeout(10.0)
_transport: httpx.AsyncBaseTransport | None = None  # replaced in tests


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    chat_url: str | None  # for the OpenAI package. None: it has a package of its own


PROVIDERS: dict[str, Provider] = {x.id: x for x in (
    Provider("openai", "OpenAI", "https://api.openai.com/v1"),
    Provider("anthropic", "Anthropic", None),
    Provider("gemini", "Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai/"),
    Provider("grok", "xAI Grok", "https://api.grok.com/v1"),
    Provider("groq", "Groq", "https://api.groq.com/openai/v1"),
    Provider("openrouter", "OpenRouter", "https://openrouter.ai/api/v1"),
)}


# ── Whose model it is ─────────────────────────────────────

def split(ref: str) -> tuple[str, str]:
    """The company and the name it knows. "ollama" for everything that does not name a company."""
    provider, found, name = ref.partition(SEPARATOR)
    return (provider, name) if found and name and provider in PROVIDERS else ("ollama", ref)


def shown(ref: str) -> str:
    """The name for the page."""
    return split(ref)[1]


# How earlier versions told companies apart. Only for what they saved; a new model always comes with its company.
_BEFORE = (("groq-", "groq"), ("gpt-", "openai"), ("o1", "openai"), ("o3", "openai"), ("o4", "openai"), ("chatgpt-", "openai"),
           ("text-embedding-", "openai"), ("claude-", "anthropic"), ("gemini-", "gemini"), ("grok-", "grok"))


def from_before(name: str) -> str:
    """A cloud model or judge that an earlier version saved, with its company. A name with a tag was a local one then too."""
    if split(name)[0] != "ollama" or ":" in name:
        return name
    for start, provider in _BEFORE:
        if name.startswith(start):
            return f"{provider}{SEPARATOR}{name.removeprefix('groq-')}"
    return name


def as_now(key: str, value: str) -> str:
    """A setting that names models, as this version writes them."""
    if key == "judge_model":
        return from_before(value)
    if key == "allowed_eval_models" and value:
        try:
            return json.dumps({provider: [m if split(m)[0] == provider else f"{provider}{SEPARATOR}{m.removeprefix('groq-') if provider == 'groq' else m}" for m in models]
                               for provider, models in json.loads(value).items()})
        except (ValueError, AttributeError, TypeError):
            return ""
    return value


def with_company(ref: str) -> str:
    """For when two companies offer a model of the same name."""
    provider, name = split(ref)
    return f"{name} ({name_of(provider)})" if provider in PROVIDERS else name


def ref_of(name: str, family: str | None) -> str:
    """How to ask a model that has a row. Only a row marked as cloud can name a company."""
    return from_before(name) if family == "cloud" else name


# ── Why something did not work ────────────────────────────

Kind = Literal["no_key", "refused", "no_credit", "no_model", "private", "not_allowed", "busy", "offline", "other"]


@dataclass(frozen=True)
class Problem:
    kind: Kind
    message: str            # for a person
    said: str | None = None  # the company's own words

    @property
    def permanent(self) -> bool:
        """Asking again will not help until someone changes something."""
        return self.kind not in ("busy", "offline", "other")


def name_of(provider: str) -> str:
    return PROVIDERS[provider].name if provider in PROVIDERS else "Ollama"


_KEYLIKE = re.compile(r"\b(?:sk|gsk|xai|AIza|Bearer)[-_ ]?[\w*.\-]{6,}")


def without_keys(text: str, key: str | None = None) -> str:
    """Some companies repeat the key in their answer."""
    if key:
        text = text.replace(key, "…")
    return _KEYLIKE.sub("…", text)


def _words(body: Any) -> tuple[str, str]:
    """What an error says, and its codes, whichever of their shapes it has. Gemini wraps it in a list."""
    if isinstance(body, list):
        body = body[0] if body else None
    outer = body if isinstance(body, dict) else {}
    error = outer.get("error", body)
    if not isinstance(error, dict):
        return str(error or ""), str(outer.get("code") or "")
    details = error.get("details") if isinstance(error.get("details"), dict) else {}
    codes = (error.get("code"), error.get("type"), error.get("status"), details.get("error_code"))
    return str(error.get("message") or outer.get("message") or ""), " ".join(str(x) for x in codes if x)


# A limit for a minute or a day passes by itself. Its text often names billing or a quota too, so it is looked for first.
_PASSES = ("rate_limit_exceeded", "rate_limit_error", "rate limit reached", "per minute", "try again in", "retry in", "requests per", "tokens per")
_NO_CREDIT = ("credit_balance", "credit balance", "insufficient_quota", "insufficient credits", "available credits", "any credits", "billing_error",
              "spend_limit", "spend limit", "spending limit", "usage_limit", "usage limits")


def passes_by_itself(text: str) -> bool:
    return any(part in text.lower() for part in _PASSES)


def explain(provider: str, status: int | None, body: Any = None, key: str | None = None) -> Problem:
    """An answer that was an error, in plain words. No status: there was no answer."""
    name = name_of(provider)
    if status is None:
        return Problem("offline", f"EvalBench could not reach {name}. Check your internet connection." if provider in PROVIDERS
                       else "Ollama does not answer. Is it running?")
    message, codes = _words(body)
    said = without_keys(message, key)[:300] or None
    text = f"{message} {codes}".lower()

    def has(*parts: str) -> bool:
        return any(part in text for part in parts)

    if status == 402 or (has(*_NO_CREDIT) and not (status == 429 and passes_by_itself(text) and not has("insufficient_quota", "spend_limit"))):
        return Problem("no_credit", f"{name} says this account has no credit left, or has reached its spending limit.", said)
    if status == 401 or status in (400, 403) and has("api key", "api_key", "authentication"):
        return Problem("refused", f"{name} refused this key. It may be mistyped, switched off, or made for something else.", said)
    if provider == "openrouter" and status == 404 and has("data policy", "no endpoints", "no allowed providers"):
        return Problem("private", "No company at OpenRouter offers this model without keeping your questions. "
                                  "Choose another model, or change that under OpenRouter in Settings.", said)
    if status == 404 or has("model_not_found", "not a chat model", "model not found", "not a valid model"):
        return Problem("no_model", f"{name} has no such model for this key, or it cannot be asked questions this way.", said)
    if status == 403:
        return Problem("not_allowed", f"{name} does not allow this. The key, the account or the country may not be permitted.", said)
    if status == 429:
        return Problem("busy", f"{name} got too many requests at once. Wait a little and try again.", said)
    if status >= 500:
        return Problem("busy", f"{name} has a problem of its own just now. Try again later.", said)
    return Problem("other", f"{name} answered with an error.", said)


def explain_error(provider: str, error: Exception, key: str | None = None) -> Problem:
    """The same for an error from httpx or from a company's package."""
    if isinstance(error, httpx.HTTPStatusError):
        try:
            body = error.response.json()
        except ValueError:
            body = None
        return explain(provider, error.response.status_code, body, key)
    status = getattr(error, "status_code", None)
    if isinstance(status, int):
        body = getattr(error, "body", None)
        return explain(provider, status, body if body else {"error": {"message": str(error)}}, key)
    if isinstance(error, (httpx.ReadTimeout, TimeoutError)) or type(error).__name__ == "APITimeoutError":
        return Problem("busy", f"{name_of(provider)} took too long to answer. Try again later, or choose a faster model.")
    if isinstance(error, (httpx.TransportError, ConnectionError)) or type(error).__name__ == "APIConnectionError":
        return explain(provider, None)
    return Problem("other", f"{name_of(provider)} gave an answer that could not be used.", without_keys(str(error), key)[:300] or None)


# ── What each company offers ──────────────────────────────

# Words for what a model is for, not names of models.
_NOT_FOR_TEXT = re.compile(
    r"\b(?:tts|whisper|dall-e|realtime|audio|transcribe|moderation|images?|video|sora|speech|davinci|babbage|live|robotics|"
    r"computer-use|guard|codex|deep-research|search-(?:preview|api))\b", re.I)


# At OpenAI these answer only in other ways than a chat.
_OTHER_WAYS = re.compile(r"-instruct|-pro(?:-\d{4}.*)?$")


def _made(value: Any) -> float | None:
    """A date in any of their forms, as seconds."""
    if isinstance(value, (int, float)):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _is_past(date: Any) -> bool:
    if not date:
        return False
    made = _made(date)
    if made is None:
        return False
    return made < datetime.now(timezone.utc).timestamp()


def _model(provider: str, name: str, label: str | None = None, created: Any = None, price: list[float] | None = None, finds: bool = False) -> dict:
    return {"id": f"{provider}{SEPARATOR}{name}", "label": label or name, "created": _made(created) if created else None,
            "price": price, "capabilities": ["embedding"] if finds else ["text"]}


def _get(http: httpx.AsyncClient, headers: dict[str, str]) -> Callable[..., Awaitable[dict]]:
    async def get(url: str, **params) -> dict:
        response = await http.get(url, headers=headers, params=params or None)
        response.raise_for_status()
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("The answer had an unknown form.")
        return body
    return get


async def _openai(http, key):
    data = (await _get(http, {"Authorization": f"Bearer {key}"})("https://api.openai.com/v1/models"))["data"]
    return [_model("openai", m["id"], created=m.get("created"), finds="embed" in m["id"]) for m in data
            if not _NOT_FOR_TEXT.search(m["id"]) and not _OTHER_WAYS.search(m["id"]) and not _is_past(m.get("shutdown_date"))]


async def _groq(http, key):
    data = (await _get(http, {"Authorization": f"Bearer {key}"})("https://api.groq.com/openai/v1/models"))["data"]
    return [_model("groq", m["id"], created=m.get("created"), finds="embed" in m["id"]) for m in data
            if m.get("active") is not False and not _NOT_FOR_TEXT.search(m["id"])]


async def _anthropic(http, key):
    get, found, after = _get(http, {"x-api-key": key, "anthropic-version": "2023-06-01"}), [], {}
    for _ in range(20):
        body = await get("https://api.anthropic.com/v1/models", limit=1000, **after)
        found += body["data"]
        if not body.get("has_more") or not body.get("last_id"):
            break
        after = {"after_id": body["last_id"]}
    return [_model("anthropic", m["id"], m.get("display_name"), m.get("created_at")) for m in found
            if m.get("lifecycle") != "retired" and not _is_past(m.get("retires_at"))]


async def _gemini(http, key):
    get, found, more = _get(http, {"x-goog-api-key": key}), [], {}
    for _ in range(20):
        body = await get("https://generativelanguage.googleapis.com/v1beta/models", pageSize=1000, **more)
        found += body.get("models", [])
        if not body.get("nextPageToken"):
            break
        more = {"pageToken": body["nextPageToken"]}
    out = []
    for m in found:
        name, methods = m["name"].removeprefix("models/"), m.get("supportedGenerationMethods") or []
        finds = "generateContent" not in methods
        if (not finds or "embedContent" in methods) and not _NOT_FOR_TEXT.search(name):
            out.append(_model("gemini", name, m.get("displayName"), finds=finds))
    return out


async def _grok(http, key):
    get = _get(http, {"Authorization": f"Bearer {key}"})
    about = await get("https://api.grok.com/v1/api-key")
    if any(about.get(x) for x in ("api_key_blocked", "api_key_disabled", "team_blocked")):
        raise _Refused("The key is blocked or switched off.")
    data = (await get("https://api.grok.com/v1/language-models"))["models"]

    def price(m):  # they give cents for 100 million tokens
        both = m.get("prompt_text_token_price"), m.get("completion_text_token_price")
        return [x / 10_000 for x in both] if all(isinstance(x, (int, float)) for x in both) else None
    return [_model("grok", m["id"], created=m.get("created"), price=price(m)) for m in data if "text" in (m.get("output_modalities") or ["text"])]


async def _openrouter(http, key):
    get = _get(http, {"Authorization": f"Bearer {key}"})
    await get("https://openrouter.ai/api/v1/key")  # the list below can be read by anyone, so it says nothing about the key
    data = (await get("https://openrouter.ai/api/v1/models"))["data"]

    def price(m):  # they give dollars for one token, as text. Below zero: it depends
        try:
            both = [float(m["pricing"][x]) for x in ("prompt", "completion")]
        except (KeyError, TypeError, ValueError):
            return None
        return None if min(both) < 0 else [round(x * 1_000_000, 4) for x in both]
    return [_model("openrouter", m["id"], m.get("name"), m.get("created"), price(m)) for m in data
            if (m.get("architecture") or {}).get("output_modalities", ["text"]) == ["text"]
            and not m["id"].endswith(":batch") and not _is_past(m.get("expiration_date"))]


class _Refused(Exception):
    pass


_READERS = {"openai": _openai, "anthropic": _anthropic, "gemini": _gemini, "grok": _grok, "groq": _groq, "openrouter": _openrouter}


def _newest_first(models: list[dict]) -> list[dict]:
    """By date. A company without dates (Gemini) is sorted by the first number in the name, which is its version."""
    def version(m: dict) -> float:
        number = re.search(r"\d+(?:\.\d+)?", shown(m["id"]))
        return float(number[0]) if number else 0
    return sorted(models, key=lambda m: ("embedding" in m["capabilities"], -(m["created"] or 0), -version(m), m["label"].lower()))


# ── What is known, and reading it again ───────────────────

@dataclass
class Known:
    """What a company said last. State "works": the key does. "unchecked": nobody has asked yet."""
    id: str
    name: str
    has_key: bool
    state: str
    message: str
    said: str | None = None
    checked_at: str | None = None
    read_at: str | None = None  # when the list is from
    models: list[dict] = field(default_factory=list)


def is_ours(setting_key: str) -> bool:
    return setting_key.startswith(_LIST)


def key_of(db: Session, provider: str) -> str:
    row = db.get(Setting, f"{provider}_api_key")
    return decrypt_value(row.value or "").strip() if row else ""


def _kept(db: Session, provider: str) -> dict:
    row = db.get(Setting, _LIST + provider)
    try:
        found = json.loads(row.value or "{}") if row else {}
    except ValueError:
        found = {}
    return found if isinstance(found, dict) else {}


def _keep(db: Session, provider: str, **changes) -> None:
    db.merge(Setting(key=_LIST + provider, value=json.dumps({**_kept(db, provider), **changes})))
    db.commit()


def forget(db: Session, provider: str) -> None:
    """After the key has changed."""
    db.query(Setting).filter_by(key=_LIST + provider).delete()
    db.commit()


def known(db: Session, provider: str) -> Known:
    about, has_key = PROVIDERS[provider], bool(key_of(db, provider))
    if not has_key:
        return Known(provider, about.name, False, "no_key", f"There is no {about.name} key yet.")
    kept = _kept(db, provider)
    state = kept.get("state") or "unchecked"
    message = kept.get("message") or (f"{about.name} accepts this key." if state == "works" else "This key has not been checked yet.")
    return Known(provider, about.name, True, state, message, kept.get("said"), kept.get("checked_at"), kept.get("read_at"), kept.get("models") or [])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def remember(db: Session, provider: str, problem: Problem | None, key: str | None = None) -> None:
    """What a real question showed. None: it was answered, so the key works and there is credit. `key`: the one it was asked with."""
    if provider not in PROVIDERS or (key is not None and key_of(db, provider) != key):
        return
    if problem is None:
        _keep(db, provider, state="works", message=None, said=None, checked_at=_now())
    elif problem.kind in ("refused", "no_credit"):  # the others may be about one model only
        _keep(db, provider, state=problem.kind, message=problem.message, said=problem.said, checked_at=_now())


async def _read(provider: str, key: str) -> list[dict] | Problem:
    if not key.isascii() or any(c.isspace() for c in key):
        return Problem("refused", "This key has a character that keys never have, so it was not sent. Copy it again.")
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT, transport=_transport) as http:
            return _newest_first(await _READERS[provider](http, key))
    except _Refused as error:
        return Problem("refused", f"{name_of(provider)} refused this key. It is blocked or switched off.", str(error))
    except (KeyError, TypeError, AttributeError, ValueError) as error:
        logger.warning("The list of %s could not be read: %s", provider, type(error).__name__)
        return Problem("other", f"{name_of(provider)} sent a list that EvalBench could not read.")
    except Exception as error:
        return explain_error(provider, error, key)


def _take(db: Session, provider: str, key: str, found: list[dict] | Problem) -> None:
    if key_of(db, provider) != key:
        return  # another key was saved while this one was being checked
    now = _now()
    if isinstance(found, Problem):
        # Without a connection the last list is still of use. With a refused key it is not.
        gone = {"models": [], "read_at": None} if found.kind in ("refused", "not_allowed") else {}
        kept_credit = _kept(db, provider).get("state") == "no_credit" and not found.permanent
        news = {} if kept_credit else {"state": found.kind, "message": found.message, "said": found.said}
        _keep(db, provider, checked_at=now, tried_at=now, failed=True, **news, **gone)
        return
    # A free check cannot see that credit is missing, so it cannot take that back either.
    news = {} if _kept(db, provider).get("state") == "no_credit" else {"state": "works", "message": None, "said": None}
    _keep(db, provider, checked_at=now, tried_at=now, failed=False, read_at=now, models=found, **news)


async def refresh(db: Session, provider: str, again: bool = False) -> Known:
    """Ask the company now: does the key work, and what can it use? Free. `again`: someone says that missing credit was added."""
    key = key_of(db, provider)
    if again and _kept(db, provider).get("state") == "no_credit":
        _keep(db, provider, state="unchecked", message=None, said=None)
    if key:
        _take(db, provider, key, await _read(provider, key))
    return known(db, provider)


def _is_due(kept: dict) -> bool:
    def older(when: str | None, than: timedelta) -> bool:
        made = _made(when) if when else None
        return made is None or datetime.now(timezone.utc).timestamp() - made > than.total_seconds()
    if kept.get("failed"):
        return older(kept.get("tried_at"), TRY_AGAIN_AFTER)
    return older(kept.get("read_at"), FRESH_FOR)


async def everything(db: Session) -> list[Known]:
    """Every company. A list that is old is read again first, all at the same time."""
    due = {x: key for x in PROVIDERS if (key := key_of(db, x)) and _is_due(_kept(db, x))}
    for (provider, key), found in zip(due.items(), await asyncio.gather(*(_read(x, key) for x, key in due.items()))):
        _take(db, provider, key, found)
    return [known(db, x) for x in PROVIDERS]
