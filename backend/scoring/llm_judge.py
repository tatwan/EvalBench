import asyncio
import re
from typing import Any, NamedTuple, Optional, Tuple
from sqlalchemy.orm import Session
from backend.models import Setting
from backend.security import decrypt_value, is_sensitive
from backend.services.ollama import get_ollama_base
from backend.services.provider_chat import send_chat

JUDGE_ROOM = 4096  # tokens, so a judge that always thinks still reaches its score


class JudgeScore(NamedTuple):
    """A score from 0 to 1, or None when it could not be judged. None is never a zero."""
    score: float | None
    rationale: str


# Standard Prompt Templates for G-Eval
PROMPTS = {
    "fluency": """You are an expert linguistic evaluator.
Score the following text from 1 to 5 based on its fluency, grammar, and readability.
A score of 1 means completely unreadable.
A score of 5 means perfect native-like fluency.

Text to evaluate:
{output}

Provide a short 1-2 sentence justification, followed by a newline, followed by the integer score (1-5).
Format:
Justification: <rationale>
Score: <int>""",

    "relevance": """You are an expert evaluator.
Score how relevant the model's output is to the given prompt from 1 to 5.
A score of 1 means completely irrelevant or off-topic.
A score of 5 means perfectly relevant and answers the prompt directly.

Prompt: {input}
Output: {output}

Provide a short 1-2 sentence justification, followed by a newline, followed by the integer score (1-5).
Format:
Justification: <rationale>
Score: <int>""",

    "coherence": """You are an expert evaluator.
Score the coherence and logical flow of the following text from 1 to 5.
A score of 1 means self-contradictory and disjointed.
A score of 5 means perfectly logical, cohesive, and easy to follow.

Text to evaluate:
{output}

Provide a short 1-2 sentence justification, followed by a newline, followed by the integer score (1-5).
Format:
Justification: <rationale>
Score: <int>""",

    "correctness": """You are an expert evaluator.
Score the factual correctness of the model's output compared to the expected correct answer from 1 to 5.
A score of 1 means completely incorrect or contradicting the expected answer.
A score of 5 means perfectly correct and factually aligned with the expected answer.

Prompt: {input}
Expected Answer: {expected}
Model Output: {output}

Provide a short 1-2 sentence justification, followed by a newline, followed by the integer score (1-5).
Format:
Justification: <rationale>
Score: <int>""",

    "faithfulness": """You are an expert evaluator.
Score the faithfulness of the model's output to the provided source context from 1 to 5.
A score of 1 means the output is entirely hallucinated or contradicts the source context.
A score of 5 means the output is strictly grounded in the provided source context without any hallucination.

Context: {context}
Model Output: {output}

Provide a short 1-2 sentence justification, followed by a newline, followed by the integer score (1-5).
Format:
Justification: <rationale>
Score: <int>"""
}

FALSEY_SETTING_VALUES = {"", "0", "false", "no", "off"}


def _provider_for_model(model_name: str | None) -> tuple[str | None, str | None]:
    if not model_name:
        return None, None
    # Ollama gives every model a tag, as in gpt-oss:20b. Companies do not, so their names cannot take a local one.
    if ":" in model_name:
        return "ollama", model_name
    if model_name.startswith("groq-"):
        return "groq", model_name.removeprefix("groq-")
    if model_name.startswith(("gpt-", "o1", "o3", "o4", "chatgpt-", "text-embedding-")):
        return "openai", model_name
    if model_name.startswith("claude-"):
        return "anthropic", model_name
    if model_name.startswith("gemini-"):
        return "gemini", model_name
    if model_name.startswith("grok-"):
        return "grok", model_name
    return "ollama", model_name


def _decrypted_settings(db: Session) -> dict[str, str]:
    raw_settings = {s.key: s.value for s in db.query(Setting).all()}
    settings: dict[str, str] = {}
    for k, v in raw_settings.items():
        settings[k] = decrypt_value(v or "") if is_sensitive(k) else (v or "")
    return settings


def _setting_enabled(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() not in FALSEY_SETTING_VALUES


def judge_is_enabled(db: Session) -> bool:
    settings = _decrypted_settings(db)
    return _setting_enabled(settings.get("judge_enabled"), default=True)


def get_judge_model_name(db: Session) -> str | None:
    settings = _decrypted_settings(db)
    judge_model = (settings.get("judge_model") or "").strip()
    return judge_model or None


def get_model_client(db: Session, model_name: str | None) -> Tuple[Optional[Any], Optional[str], Optional[Any], Optional[str]]:
    """Return a provider client for the requested model id plus the invocation model name."""
    if not model_name:
        return None, None, None, None

    settings = _decrypted_settings(db)
    provider, invocation_model = _provider_for_model(model_name)
    if not provider or not invocation_model:
        return None, None, None, "Model provider could not be determined."

    base_url = get_ollama_base() + "/v1"
    api_key = "ollama"  # it needs none, and must never get the key of a company

    if provider == "openai":
        base_url = "https://api.openai.com/v1"
        api_key = settings.get("openai_api_key", "")
    elif provider == "gemini":
        base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
        api_key = settings.get("gemini_api_key", "")
    elif provider == "grok":
        base_url = "https://api.x.ai/v1"
        api_key = settings.get("grok_api_key", "")
    elif provider == "groq":
        base_url = "https://api.groq.com/openai/v1"
        api_key = settings.get("groq_api_key", "")
    elif provider == "anthropic":
        api_key = settings.get("anthropic_api_key", "")
        try:
            import anthropic
        except ImportError:
            return None, invocation_model, None, "The Python package “anthropic” is not installed, and Claude models need it."
        anthropic_client = anthropic.Anthropic(api_key=api_key)
        return None, invocation_model, anthropic_client, None

    try:
        from openai import OpenAI
    except ImportError:
        return None, invocation_model, None, "The Python package “openai” is not installed, and cloud models need it."

    client = OpenAI(base_url=base_url, api_key=api_key)
    return client, invocation_model, None, None


def get_judge_client(db: Session) -> Tuple[Optional[Any], Optional[str], Optional[Any], Optional[str]]:
    """Return the judge client, invocation model name, optional Anthropic client, and any setup error."""
    settings = _decrypted_settings(db)
    if not _setting_enabled(settings.get("judge_enabled"), default=True):
        return None, None, None, None

    judge_model = (settings.get("judge_model") or "").strip()
    if not judge_model:
        return None, None, None, None

    provider, invocation_model = _provider_for_model(judge_model)
    provider_key_map = {
        "openai": "openai_api_key",
        "anthropic": "anthropic_api_key",
        "gemini": "gemini_api_key",
        "groq": "groq_api_key",
        "grok": "grok_api_key",
    }
    provider_key = provider_key_map.get(provider or "")
    if provider_key and not (settings.get(provider_key) or "").strip():
        return None, invocation_model, None, None

    return get_model_client(db, judge_model)

_SCALE = re.compile(r"[(\[]\s*1\s*(?:-|to)\s*5\s*[)\]]", re.I)
_SCORE = re.compile(r"\bscore\b[^\w\n-]*(\d+(?:\.\d+)?)", re.I)


def parse_score(reply: str) -> float | None:
    """The last 1 to 5 score in a judge's reply, from 0 to 1. None if there is no such score."""
    lines = reply.strip().splitlines()
    found = _SCORE.findall(_SCALE.sub("", reply))
    if not found and lines and re.fullmatch(r"\d+", lines[-1].strip()):
        found = [lines[-1].strip()]
    if not found or not 1 <= float(found[-1]) <= 5:
        return None
    return (float(found[-1]) - 1) / 4


def ask_judge(client: Any, anthropic_client: Any, model: str, prompt: str) -> JudgeScore:
    try:
        reply = send_chat(
            client, anthropic_client, model=model, prompt=prompt, max_tokens=JUDGE_ROOM, temperature=0,
            thinking_off=True, system="You are a strict and objective evaluator.",
        ).text
    except Exception as error:
        return JudgeScore(None, f"Judge API Error: {error}")
    score = parse_score(reply)
    if score is None:
        return JudgeScore(None, f"The judge gave no score that could be read. It said: {reply or 'nothing'}")
    return JudgeScore(score, reply)


def evaluate_with_llm(
    db: Session, metric_name: str, input_text: str, output_text: str, context_text: str = "", expected_text: str = "",
) -> JudgeScore:
    """Score one answer with the judge from Settings. Each criterion gets the material it needs, or is not asked."""
    client, model, anthropic_client, setup_error = get_judge_client(db)
    if setup_error:
        return JudgeScore(None, setup_error)
    if (not client and not anthropic_client) or not model:
        return JudgeScore(None, "Judge model not configured in Settings.")

    criterion = metric_name.removeprefix("llm_")
    if criterion == "correctness" and not expected_text:
        return JudgeScore(None, "There is no expected answer to compare with.")
    if criterion == "faithfulness" and not context_text:
        return JudgeScore(None, "There is no source text to compare with.")
    prompt = PROMPTS.get(criterion, PROMPTS["coherence"]).format(
        input=input_text, output=output_text, context=context_text, expected=expected_text)
    return ask_judge(client, anthropic_client, model, prompt)


def has_key(db: Session, model_name: str) -> bool:
    """Whether a cloud model can be asked: its provider has a key in Settings."""
    provider, _ = _provider_for_model(model_name)
    return provider != "ollama" and bool(_decrypted_settings(db).get(f"{provider}_api_key", "").strip())


async def async_generate_model_output(db: Session, model_name: str, prompt: str) -> dict:
    """Generate text output for either a local Ollama model or a configured cloud provider model."""
    provider, invocation_model = _provider_for_model(model_name)
    if provider == "ollama":
        from backend.services.ollama import generate as ollama_generate
        return await ollama_generate(model_name, prompt)

    client, model, anthropic_client, setup_error = get_model_client(db, model_name)
    if setup_error:
        return {"ok": False, "error": setup_error}

    if not client and not anthropic_client:
        return {"ok": False, "error": "No model client available."}
    try:
        reply = await asyncio.to_thread(
            send_chat, client, anthropic_client, model=model, prompt=prompt, max_tokens=1024,
            temperature=None if anthropic_client else 0.7)
        return {"ok": True, "response": reply.text}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
