import asyncio
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Setting, EvalRun, EvalResult, ArenaBattle, EloRating, ResponseCache, Model, Answer, CheckRow
from backend.schemas import (
    ProviderOut,
    SettingConnectionTestIn,
    SettingConnectionTestOut,
    SettingOut,
    SettingUpdate,
)
from backend.scoring.llm_judge import TEST_SENTENCE, get_judge_model_name, reason_of, try_judge
from backend.security import encrypt_value, is_sensitive
from backend.services import providers
from backend.services.ollama import check_status, get_ollama_base, invalidate_host_cache

router = APIRouter(prefix="/api/settings", tags=["settings"])


def _safe_out(setting: Setting) -> SettingOut:
    """A setting for the page. A key stays here: the page only hears whether there is one."""
    secret = is_sensitive(setting.key)
    return SettingOut(key=setting.key, value=None if secret else providers.as_now(setting.key, setting.value or ""), is_set=bool(setting.value))


@router.get("", response_model=List[SettingOut])
def get_all_settings(db: Session = Depends(get_db)):
    """Every setting. Keys are left out."""
    return [_safe_out(s) for s in db.query(Setting).all() if not providers.is_ours(s.key)]


@router.put("/{key}", response_model=SettingOut)
def update_setting(key: str, payload: SettingUpdate, db: Session = Depends(get_db)):
    """Set or update a specific configuration value. API keys are encrypted before storage."""
    if providers.is_ours(key):
        raise HTTPException(status_code=400, detail="EvalBench keeps this itself.")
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
    if (provider := key.removesuffix("_api_key")) != key and provider in providers.PROVIDERS:
        providers.forget(db, provider)

    return _safe_out(setting)


@router.get("/providers", response_model=list[ProviderOut])
async def get_providers(db: Session = Depends(get_db)):
    """Every company: whether its key works and the models it offers. A list that is old is read again first."""
    return await providers.everything(db)


@router.post("/providers/{provider}/check", response_model=ProviderOut)
async def check_provider(provider: str, again: bool = False, db: Session = Depends(get_db)):
    """Ask the company now, for free: does the saved key work, and what can it use?"""
    if provider not in providers.PROVIDERS:
        raise HTTPException(status_code=404, detail="EvalBench does not know this company.")
    return await providers.refresh(db, provider, again)


@router.post("/test-connection", response_model=SettingConnectionTestOut)
async def test_connection(payload: SettingConnectionTestIn, db: Session = Depends(get_db)):
    """Ollama for free, or the judge with one tiny real question, which costs a little when it is in the cloud."""
    def answer(ok: bool, message: str, details: str | None = None, **more) -> SettingConnectionTestOut:
        return SettingConnectionTestOut(target=payload.target, ok=ok, message=message, details=details, **more)

    if payload.target == "ollama":
        host = (payload.ollama_host or "").strip() or get_ollama_base()
        result = await check_status(host)
        if not result["ok"]:
            return answer(False, f"Ollama does not answer at {host}.", result.get("error"))
        count = result["model_count"]
        return answer(True, f"Ollama answers at {host}. It has {count} model{'' if count == 1 else 's'}.")

    ref = providers.from_before((payload.judge_model or "").strip()) or get_judge_model_name(db)
    if not ref:
        return answer(False, "No judge model is chosen yet.")
    judged = await asyncio.to_thread(try_judge, db, ref)
    if judged.score is None:
        return answer(False, judged.problem.message if judged.problem else judged.rationale, judged.problem.said if judged.problem else None)
    return answer(True, "The judge works.", sample=TEST_SENTENCE, score=round(judged.score * 4) + 1, reason=reason_of(judged.rationale))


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
