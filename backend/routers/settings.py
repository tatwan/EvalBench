import importlib.util

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session
from typing import List

from backend.database import get_db
from backend.models import Setting, EvalRun, EvalResult, ArenaBattle, EloRating, ResponseCache, Model, Answer, CheckRow
from backend.schemas import (
    SettingConnectionTestIn,
    SettingConnectionTestOut,
    SettingOut,
    SettingUpdate,
)
from backend.scoring.llm_judge import _provider_for_model
from backend.security import encrypt_value, decrypt_value, is_sensitive
from backend.services.ollama import check_status, get_ollama_base, invalidate_host_cache

router = APIRouter(prefix="/api/settings", tags=["settings"])

EVAL_PROVIDERS = ("openai", "anthropic", "gemini", "groq", "grok")


PROVIDER_NAMES = {"openai": "OpenAI", "anthropic": "Anthropic", "gemini": "Google Gemini", "groq": "Groq", "grok": "xAI Grok"}


def _safe_out(setting: Setting) -> SettingOut:
    """A setting for the page. A key stays here: the page only hears whether there is one."""
    secret = is_sensitive(setting.key)
    return SettingOut(key=setting.key, value=None if secret else setting.value or "", is_set=bool(setting.value))


def _current_settings(db: Session) -> dict[str, str]:
    settings: dict[str, str] = {}
    for setting in db.query(Setting).all():
        value = setting.value or ""
        settings[setting.key] = decrypt_value(value) if is_sensitive(setting.key) else value
    return settings


def _provider_for_judge_model(judge_model: str | None) -> str | None:
    return _provider_for_model(judge_model)[0]


def _capabilities_for_model(model_id: str, generation_methods: list[str] | None = None) -> list[str]:
    lowered = model_id.lower()
    capabilities: list[str] = []
    methods = {method.lower() for method in generation_methods or []}
    if any("embed" in method for method in methods) or any(token in lowered for token in ("embed", "embedding", "text-embedding")):
        capabilities.append("embedding")
    if any("generate" in method or "message" in method for method in methods) or not methods:
        if not any(token in lowered for token in ("tts", "whisper", "audio", "image", "realtime", "search", "transcribe")):
            capabilities.append("text")
    return capabilities or ["text"]


@router.get("", response_model=List[SettingOut])
def get_all_settings(db: Session = Depends(get_db)):
    """Every setting. Keys are left out."""
    settings = db.query(Setting).all()
    return [_safe_out(s) for s in settings]


@router.put("/{key}", response_model=SettingOut)
def update_setting(key: str, payload: SettingUpdate, db: Session = Depends(get_db)):
    """Set or update a specific configuration value. API keys are encrypted before storage."""
    raw_value = payload.value or ""

    # Encrypt sensitive keys before writing to DB
    stored_value = encrypt_value(raw_value) if is_sensitive(key) and raw_value else raw_value

    setting = db.query(Setting).filter_by(key=key).first()
    if setting:
        setting.value = stored_value
    else:
        setting = Setting(key=key, value=stored_value)
        db.add(setting)

    db.commit()
    db.refresh(setting)

    # Bust the in-memory host cache when the Ollama URL changes
    if key == "ollama_host":
        invalidate_host_cache()

    return _safe_out(setting)


@router.post("/test-connection", response_model=SettingConnectionTestOut)
async def test_connection(payload: SettingConnectionTestIn, db: Session = Depends(get_db)):
    settings = _current_settings(db)
    overrides = {
        "ollama_host": payload.ollama_host,
        "judge_model": payload.judge_model,
        "openai_api_key": payload.openai_api_key,
        "anthropic_api_key": payload.anthropic_api_key,
        "gemini_api_key": payload.gemini_api_key,
        "groq_api_key": payload.groq_api_key,
        "grok_api_key": payload.grok_api_key,
    }
    for key, value in overrides.items():
        if value is not None:
            settings[key] = value

    target = payload.target

    def answer(ok: bool, message: str, details: str | None = None) -> SettingConnectionTestOut:
        return SettingConnectionTestOut(target=target, ok=ok, message=message, details=details)

    host = settings.get("ollama_host", "").strip() or get_ollama_base()
    if target == "ollama":
        result = await check_status(host)
        if not result["ok"]:
            return answer(False, f"Ollama does not answer at {host}.", result.get("error"))
        count = result["model_count"]
        return answer(True, f"Ollama answers at {host}. It has {count} model{'' if count == 1 else 's'}.")

    if target in EVAL_PROVIDERS:
        name, key = PROVIDER_NAMES[target], (settings.get(f"{target}_api_key") or "").strip()
        if not key:
            return answer(False, f"There is no {name} key yet.")
        looks_right = {
            "openai": key.startswith("sk-"),
            "anthropic": key.startswith("sk-ant-"),
            "gemini": key.startswith("AIza") or len(key) >= 20,
            "groq": key.startswith("gsk_"),
            "grok": key.startswith("xai-") or len(key) >= 10,
        }[target]
        if not looks_right:
            return answer(False, f"The format looks unusual for a {name} key. Check that all of it was copied.")
        return answer(True, f"The {name} key looks right.", "Only its format was checked. Nothing was sent.")

    judge_model = (settings.get("judge_model") or "").strip()
    if not judge_model:
        return answer(False, "No judge model is chosen yet.")
    provider = _provider_for_judge_model(judge_model)
    if provider == "ollama":
        result = await check_status(host)
        return answer(result["ok"], f"{judge_model} can score answers through Ollama." if result["ok"]
                      else f"{judge_model} needs Ollama, which does not answer at {host}.", result.get("error"))
    if not (settings.get(f"{provider}_api_key") or "").strip():
        return answer(False, f"{judge_model} needs a {PROVIDER_NAMES[provider]} key.")
    package = "anthropic" if provider == "anthropic" else "openai"
    if importlib.util.find_spec(package) is None:
        return answer(False, f"{judge_model} needs the Python package “{package}”, which is not installed.")
    return answer(True, f"{judge_model} is ready to score answers.", f"It uses your {PROVIDER_NAMES[provider]} key. Nothing was sent.")


@router.get("/judge-models")
async def get_judge_models(db: Session = Depends(get_db)):
    """
    Fetch available chat/completion models from each configured provider.
    Returns grouped by provider. Falls back to empty list for unconfigured providers.
    """
    import httpx

    # Read decrypted API keys from settings
    all_settings = {s.key: s.value for s in db.query(Setting).all()}

    def _key(name: str) -> str:
        raw = all_settings.get(name, "")
        try:
            return decrypt_value(raw).strip() if raw else ""
        except Exception:
            return raw.strip() if raw else ""

    openai_key    = _key("openai_api_key")
    anthropic_key = _key("anthropic_api_key")
    gemini_key    = _key("gemini_api_key")
    groq_key      = _key("groq_api_key")
    grok_key      = _key("grok_api_key")

    result: dict[str, list[dict]] = {
        "openai": [], "anthropic": [], "gemini": [], "groq": [], "grok": []
    }

    async with httpx.AsyncClient(timeout=8.0) as client:

        # OpenAI
        if openai_key:
            try:
                r = await client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {openai_key}"},
                )
                if r.status_code == 200:
                    KEEP = ("gpt-", "o1", "o3", "o4", "chatgpt-")
                    SKIP = ("instruct", "tts", "whisper", "dall-e", "embedding", "realtime", "audio", "search", "transcribe")
                    models = sorted(
                        [m for m in r.json().get("data", [])
                         if any(m["id"].startswith(p) for p in KEEP)
                         and not any(s in m["id"] for s in SKIP)],
                        key=lambda m: m.get("created", 0), reverse=True
                    )
                    result["openai"] = [{"id": m["id"], "label": m["id"]} for m in models[:15]]
            except Exception:
                pass

        # Anthropic
        if anthropic_key:
            try:
                r = await client.get(
                    "https://api.anthropic.com/v1/models",
                    headers={"x-api-key": anthropic_key, "anthropic-version": "2023-06-01"},
                )
                if r.status_code == 200:
                    models = sorted(
                        [m for m in r.json().get("data", []) if not m.get("deprecated_at")],
                        key=lambda m: m.get("created_at", ""), reverse=True
                    )
                    result["anthropic"] = [{"id": m["id"], "label": m.get("display_name", m["id"])} for m in models[:10]]
            except Exception:
                pass

        # Gemini
        if gemini_key:
            try:
                r = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params={"key": gemini_key},
                )
                if r.status_code == 200:
                    models = [
                        m for m in r.json().get("models", [])
                        if "generateContent" in m.get("supportedGenerationMethods", [])
                        and m.get("name", "").startswith("models/gemini-")
                    ]
                    result["gemini"] = [
                        {"id": m["name"].replace("models/", ""), "label": m.get("displayName", m["name"].replace("models/", ""))}
                        for m in models[:10]
                    ]
            except Exception:
                pass

        # Groq
        if groq_key:
            try:
                r = await client.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {groq_key}"},
                )
                if r.status_code == 200:
                    SKIP_GROQ = ("whisper", "tts", "guard", "embed")
                    models = [
                        m for m in r.json().get("data", [])
                        if not any(s in m["id"] for s in SKIP_GROQ)
                    ]
                    result["groq"] = [{"id": f"groq-{m['id']}", "label": m["id"]} for m in models[:10]]
            except Exception:
                pass

        # xAI Grok
        if grok_key:
            try:
                r = await client.get(
                    "https://api.x.ai/v1/models",
                    headers={"Authorization": f"Bearer {grok_key}"},
                )
                if r.status_code == 200:
                    models = [
                        m for m in r.json().get("data", [])
                        if not any(token in m["id"] for token in ("audio", "image", "realtime"))
                    ]
                    result["grok"] = [{"id": m["id"], "label": m["id"]} for m in models[:10]]
            except Exception:
                pass

    return result


@router.get("/eval-models")
async def get_eval_models(db: Session = Depends(get_db)):
    """
    Fetch available provider models for use as evaluated cloud/frontier models.
    Includes capability hints so the wizard can separate text vs embedding tasks.
    """
    import httpx

    all_settings = {s.key: s.value for s in db.query(Setting).all()}

    def _key(name: str) -> str:
        raw = all_settings.get(name, "")
        try:
            return decrypt_value(raw).strip() if raw else ""
        except Exception:
            return raw.strip() if raw else ""

    openai_key = _key("openai_api_key")
    anthropic_key = _key("anthropic_api_key")
    gemini_key = _key("gemini_api_key")
    groq_key = _key("groq_api_key")
    grok_key = _key("grok_api_key")

    result: dict[str, list[dict]] = {provider: [] for provider in EVAL_PROVIDERS}

    async with httpx.AsyncClient(timeout=8.0) as client:
        if openai_key:
            try:
                r = await client.get(
                    "https://api.openai.com/v1/models",
                    headers={"Authorization": f"Bearer {openai_key}"},
                )
                if r.status_code == 200:
                    SKIP = ("tts", "whisper", "dall-e", "realtime", "audio", "search", "transcribe")
                    models = [
                        m for m in r.json().get("data", [])
                        if not any(token in m["id"] for token in SKIP)
                    ]
                    result["openai"] = [
                        {
                            "id": m["id"],
                            "label": m["id"],
                            "capabilities": _capabilities_for_model(m["id"]),
                        }
                        for m in models[:25]
                    ]
            except Exception:
                pass

        if anthropic_key:
            try:
                r = await client.get(
                    "https://api.anthropic.com/v1/models",
                    headers={"x-api-key": anthropic_key, "anthropic-version": "2023-06-01"},
                )
                if r.status_code == 200:
                    models = sorted(
                        [m for m in r.json().get("data", []) if not m.get("deprecated_at")],
                        key=lambda m: m.get("created_at", ""),
                        reverse=True,
                    )
                    result["anthropic"] = [
                        {
                            "id": m["id"],
                            "label": m.get("display_name", m["id"]),
                            "capabilities": ["text"],
                        }
                        for m in models[:10]
                    ]
            except Exception:
                pass

        if gemini_key:
            try:
                r = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params={"key": gemini_key},
                )
                if r.status_code == 200:
                    models = [m for m in r.json().get("models", []) if m.get("name", "").startswith("models/gemini-")]
                    result["gemini"] = [
                        {
                            "id": m["name"].replace("models/", ""),
                            "label": m.get("displayName", m["name"].replace("models/", "")),
                            "capabilities": _capabilities_for_model(
                                m["name"].replace("models/", ""),
                                m.get("supportedGenerationMethods", []),
                            ),
                        }
                        for m in models[:15]
                    ]
            except Exception:
                pass

        if groq_key:
            try:
                r = await client.get(
                    "https://api.groq.com/openai/v1/models",
                    headers={"Authorization": f"Bearer {groq_key}"},
                )
                if r.status_code == 200:
                    SKIP_GROQ = ("whisper", "tts", "guard", "audio")
                    models = [
                        m for m in r.json().get("data", [])
                        if not any(token in m["id"] for token in SKIP_GROQ)
                    ]
                    result["groq"] = [
                        {
                            "id": f"groq-{m['id']}",
                            "label": m["id"],
                            "capabilities": _capabilities_for_model(m["id"]),
                        }
                        for m in models[:15]
                    ]
            except Exception:
                pass

        if grok_key:
            try:
                r = await client.get(
                    "https://api.x.ai/v1/models",
                    headers={"Authorization": f"Bearer {grok_key}"},
                )
                if r.status_code == 200:
                    models = [
                        m for m in r.json().get("data", [])
                        if not any(token in m["id"] for token in ("audio", "image", "realtime"))
                    ]
                    result["grok"] = [
                        {
                            "id": m["id"],
                            "label": m.get("id", ""),
                            "capabilities": _capabilities_for_model(m["id"]),
                        }
                        for m in models[:15]
                    ]
            except Exception:
                pass

    return result


def _delete_history(db: Session) -> None:
    for table in (CheckRow, Answer, EvalResult, EvalRun, ArenaBattle, EloRating, ResponseCache):
        db.query(table).delete()
    db.query(Model).filter(Model.family == "cloud").delete()


@router.post("/wipe-data")
def wipe_data(db: Session = Depends(get_db)):
    """Permanently delete all answers, checks, results, runs, battles, elo ratings, and cached responses."""
    _delete_history(db)
    try:
        db.execute(
            text(
                "DELETE FROM sqlite_sequence "
                "WHERE name IN ('checks', 'answers', 'eval_results', 'eval_runs', 'arena_battles', 'models')"
            )
        )
    except Exception:
        # Newer databases have no sqlite_sequence table.
        db.rollback()
        _delete_history(db)
    db.commit()
    return {"message": "All captured stats, runs, and evals have been permanently deleted."}
