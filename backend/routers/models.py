from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.schemas import ModelOut
from backend.services import storage
from backend.services.ollama import list_models

router = APIRouter(prefix="/api/models", tags=["models"])


@router.get("", response_model=list[ModelOut])
async def get_models(db: Session = Depends(get_db)):
    models = storage.get_all_models(db)
    ollama_models = await list_models()
    installed_names = {m.get("name", "") for m in (ollama_models or [])}
    has_ollama_status = ollama_models is not None

    out: list[ModelOut] = []
    for m in models:
        if m.family == "cloud":
            is_installed = True
        elif has_ollama_status:
            is_installed = m.name in installed_names
        else:
            is_installed = True
        out.append(
            ModelOut(
                id=m.id,
                name=m.name,
                family=m.family,
                params=m.params,
                quantization=m.quantization,
                size_gb=m.size_gb,
                is_installed=is_installed,
            )
        )
    return out


@router.post("/discover", response_model=list[ModelOut])
async def discover_models(db: Session = Depends(get_db)):
    ollama_models = await list_models()
    models = storage.upsert_models_from_ollama(db, ollama_models or [])
    installed_names = {m.get("name", "") for m in (ollama_models or [])}

    out: list[ModelOut] = []
    for m in models:
        is_installed = True if m.family == "cloud" else (m.name in installed_names)
        out.append(
            ModelOut(
                id=m.id,
                name=m.name,
                family=m.family,
                params=m.params,
                quantization=m.quantization,
                size_gb=m.size_gb,
                is_installed=is_installed,
            )
        )
    return out
