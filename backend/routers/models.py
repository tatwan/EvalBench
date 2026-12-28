from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.schemas import ModelOut
from backend.services import storage
from backend.services.ollama import is_installed, kind_of, list_models

router = APIRouter(prefix="/api/models", tags=["models"])


def _described(db: Session, models: list, ollama_models: list[dict] | None) -> list[ModelOut]:
    found = {m.get("name", ""): m for m in ollama_models or []}
    votes = storage.votes_per_model(db)
    out = []
    for m in models:
        abilities = found.get(m.name, {}).get("capabilities") or []
        installed = is_installed(m.name, m.family, None if ollama_models is None else set(found))
        out.append(ModelOut(
            id=m.id, name=m.name, family=m.family, params=m.params, quantization=m.quantization, size_gb=m.size_gb,
            is_installed=installed, abilities=abilities, kind=kind_of(m.name, m.family, abilities),
            votes=votes.get(m.id, {}),
        ))
    return out


@router.get("", response_model=list[ModelOut])
async def get_models(db: Session = Depends(get_db)):
    ollama_models = await list_models()
    storage.add_new_models(db, ollama_models)  # one pulled since the app started is there at once
    return _described(db, storage.get_all_models(db), ollama_models)


@router.post("/discover", response_model=list[ModelOut])
async def discover_models(db: Session = Depends(get_db)):
    ollama_models = await list_models()
    return _described(db, storage.upsert_models_from_ollama(db, ollama_models), ollama_models)
