import asyncio
import re
from typing import Any, NamedTuple, Optional, Tuple
from sqlalchemy.orm import Session
from backend.models import Setting
from backend.security import decrypt_value, is_sensitive
from backend.services import providers
from backend.services.ollama import get_ollama_base
from backend.services.provider_chat import send_chat

JUDGE_ROOM = 4096  # tokens, so a judge that always thinks still reaches its score


class JudgeScore(NamedTuple):
    """A score from 0 to 1, or None when it could not be judged. None is never a zero."""
    score: float | None
    rationale: str
    problem: providers.Problem | None = None  # why the judge could not be asked at all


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
    """The judge chosen in Settings, with its company. None: none is chosen."""
    judge_model = (_decrypted_settings(db).get("judge_model") or "").strip()
    return providers.from_before(judge_model) if judge_model else None


def get_model_client(db: Session, ref: str | None) -> Tuple[Optional[Any], Optional[str], Optional[Any], Optional[str]]:
    """A client for this model, the name its company knows, Anthropic's own client, and what is missing."""
    if not ref:
        return None, None, None, None
    settings = _decrypted_settings(db)
    provider, name = providers.split(ref)
    # Ollama needs no key, and must never get the one of a company.
    key = "ollama" if provider == "ollama" else (settings.get(f"{provider}_api_key") or "").strip()
    if not key:
        return None, name, None, f"There is no {providers.name_of(provider)} key yet. You can add one in Settings."

    if provider == "anthropic":
        try:
            import anthropic
        except ImportError:
            return None, name, None, "The Python package “anthropic” is not installed, and Claude models need it."
        own = anthropic.Anthropic(api_key=key, base_url="https://api.anthropic.com")  # or a variable of the computer could send the key elsewhere
        own.company = provider
        return None, name, own, None
    try:
        from openai import OpenAI
    except ImportError:
        return None, name, None, "The Python package “openai” is not installed, and cloud models need it."
    client = OpenAI(base_url=get_ollama_base() + "/v1" if provider == "ollama" else providers.PROVIDERS[provider].chat_url, api_key=key)
    client.company = provider
    if provider == "openrouter" and _setting_enabled(settings.get("openrouter_private")):
        client.extra_body = {"provider": {"data_collection": "deny"}}
    return client, name, None, None


def get_judge_client(db: Session) -> Tuple[Optional[Any], Optional[str], Optional[Any], Optional[str]]:
    """The same for the judge. Everything is None when it is off or none is chosen."""
    return get_model_client(db, get_judge_model_name(db)) if judge_is_enabled(db) else (None, None, None, None)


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


def not_set_up(missing: str | None = None) -> JudgeScore:
    """Nobody can be asked, now or for the next answer."""
    words = missing or "Judge model not configured in Settings."
    return JudgeScore(None, words, providers.Problem("no_key", words))


def ask_judge(client: Any, anthropic_client: Any, model: str, prompt: str) -> JudgeScore:
    try:
        reply = send_chat(
            client, anthropic_client, model=model, prompt=prompt, max_tokens=JUDGE_ROOM, temperature=0,
            thinking_off=True, system="You are a strict and objective evaluator.",
        ).text
    except Exception as error:
        company = getattr(anthropic_client or client, "company", None)
        problem = providers.explain_error(company if isinstance(company, str) else "ollama", error)
        return JudgeScore(None, " ".join(filter(None, (problem.message, problem.said))), problem)
    score = parse_score(reply)
    if score is None:
        return JudgeScore(None, f"The judge gave no score that could be read. It said: {reply or 'nothing'}")
    return JudgeScore(score, reply)


def evaluate_with_llm(
    db: Session, metric_name: str, input_text: str, output_text: str, context_text: str = "", expected_text: str = "",
    judge: str | None = None,
) -> JudgeScore:
    """Score one answer with this judge, or with the one from Settings. Each criterion gets the material it needs, or is not asked."""
    client, model, anthropic_client, missing = get_model_client(db, judge) if judge else get_judge_client(db)
    if missing or not (client or anthropic_client) or not model:
        return not_set_up(missing)

    criterion = metric_name.removeprefix("llm_")
    if criterion == "correctness" and not expected_text:
        return JudgeScore(None, "There is no expected answer to compare with.")
    if criterion == "faithfulness" and not context_text:
        return JudgeScore(None, "There is no source text to compare with.")
    prompt = PROMPTS.get(criterion, PROMPTS["coherence"]).format(
        input=input_text, output=output_text, context=context_text, expected=expected_text)
    return ask_judge(client, anthropic_client, model, prompt)


def _quick(client: Any) -> Any:
    if not hasattr(client, "with_options"):
        return client
    quick = client.with_options(timeout=60, max_retries=0)  # so one test is one request
    for ours in ("company", "extra_body"):  # a copy does not take them along
        if hasattr(client, ours):
            setattr(quick, ours, getattr(client, ours))
    return quick


TEST_SENTENCE = "The cat sat quietly on the warm windowsill."


def try_judge(db: Session, ref: str) -> JudgeScore:
    """One tiny judgement, to see whether this judge works. A cloud judge is paid for it. What it shows is remembered."""
    client, model, anthropic_client, missing = get_model_client(db, ref)
    if missing or not (client or anthropic_client):
        return not_set_up(missing)
    # Someone is waiting, so it does not get the ten minutes that a long answer may take.
    client, anthropic_client = _quick(client), _quick(anthropic_client)
    provider, name = providers.split(ref)
    key = providers.key_of(db, provider)
    judged = ask_judge(client, anthropic_client, model or name, PROMPTS["fluency"].format(output=TEST_SENTENCE))
    if judged.problem or judged.score is not None:
        providers.remember(db, provider, judged.problem, key)
    return judged


_REASON = re.compile(r"\A\W*(?:justification|rationale)\W*", re.I)


def reason_of(reply: str) -> str:
    """What a judge wrote, without its score and the word before it."""
    lines = [line for line in reply.strip().splitlines() if line.strip()]
    kept = [line for line in lines if not re.match(r"\W*score\b", line, re.I) and not re.fullmatch(r"\W*[1-5](?:\s*/\s*5)?\W*", line)]
    return _REASON.sub("", "\n".join(kept)).strip()


def has_key(db: Session, ref: str) -> bool:
    """Whether a cloud model can be asked: its company has a key in Settings."""
    provider, _ = providers.split(ref)
    return provider in providers.PROVIDERS and bool(providers.key_of(db, provider))


async def async_generate_model_output(db: Session, ref: str, prompt: str) -> dict:
    """One answer from a model on this computer or in the cloud."""
    if providers.split(ref)[0] == "ollama":
        from backend.services.ollama import generate as ollama_generate
        return await ollama_generate(ref, prompt)

    client, model, anthropic_client, missing = get_model_client(db, ref)
    if missing or not (client or anthropic_client):
        return {"ok": False, "error": missing or "No model client available."}
    try:
        reply = await asyncio.to_thread(
            send_chat, client, anthropic_client, model=model, prompt=prompt, max_tokens=1024,
            temperature=None if anthropic_client else 0.7)
        return {"ok": True, "response": reply.text}
    except Exception as exc:
        problem = providers.explain_error(providers.split(ref)[0], exc)
        return {"ok": False, "error": " ".join(filter(None, (problem.message, problem.said)))}
