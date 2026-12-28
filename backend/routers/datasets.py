from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.schemas import (
    GoldenDatasetCreate,
    GoldenDatasetDetailOut,
    GoldenDatasetImport,
    GoldenDatasetImportPreviewOut,
    GoldenDatasetOut,
    GoldenDatasetTaskIn,
    GoldenItemOut,
)
from backend.services import dataset_importer, storage
from backend.services.task_info import BUILT_IN

router = APIRouter(prefix="/api/datasets", tags=["datasets"])


def _normalize_dataset_source(source: str | None) -> str:
    normalized = (source or "").strip()
    lowered = normalized.lower()
    if not normalized:
        return "manual"
    if lowered == "curated-inline":
        return "manual:derived"
    return normalized


def _serialized_dataset_source(dataset) -> str | None:
    return storage.normalized_dataset_source(
        dataset.name,
        dataset.source,
        dataset.schema_version,
    )


def _described(dataset, item_count: int, built_in: bool, run_count: int) -> dict:
    known = BUILT_IN.get(dataset.name) if built_in else None
    return {
        "id": dataset.id,
        "name": dataset.name,
        "source": _serialized_dataset_source(dataset),
        "created_at": dataset.created_at,
        "schema_version": dataset.schema_version,
        "item_count": item_count,
        "title": known.title if known else dataset.name,
        "benchmark": known.benchmark if known else None,
        "task": known.task if known else dataset.task,
        "built_in": built_in,
        "run_count": run_count,
    }


def _detail(db: Session, dataset) -> GoldenDatasetDetailOut:
    items = storage.get_dataset_items(db, dataset.id)
    built_in = bool(storage.built_in_dataset_ids(db, dataset.id))
    return GoldenDatasetDetailOut.model_validate({
        **_described(dataset, len(items), built_in, storage.runs_per_dataset(db).get(dataset.id, 0)),
        "items": [GoldenItemOut.model_validate(item) for item in items],
    })


@router.get("", response_model=list[GoldenDatasetOut])
def list_datasets(db: Session = Depends(get_db)):
    datasets = storage.get_all_datasets(db)
    counts = storage.get_dataset_item_counts(db)
    built_in, runs = storage.built_in_dataset_ids(db), storage.runs_per_dataset(db)
    return [
        GoldenDatasetOut.model_validate(
            _described(d, counts.get(d.id, 0), d.id in built_in, runs.get(d.id, 0)))
        for d in datasets
    ]


def _items_in(payload: GoldenDatasetImport) -> list[dict]:
    try:
        return dataset_importer.parse_dataset_import(payload.format, payload.content, payload.task)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _check(task: str | None, items: list[dict]) -> None:
    try:
        dataset_importer.check_items(task, items)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/import-preview", response_model=GoldenDatasetImportPreviewOut)
def preview_dataset_import(payload: GoldenDatasetImport):
    items = _items_in(payload)
    return GoldenDatasetImportPreviewOut.model_validate(
        {"count": len(items), "items": items[:5], "warnings": dataset_importer.doubts(payload.task, items)})


@router.post("", response_model=GoldenDatasetDetailOut, status_code=201)
def create_dataset(payload: GoldenDatasetCreate, db: Session = Depends(get_db)):
    items = [item.model_dump() for item in payload.items]
    _check(payload.task, items)
    dataset = storage.create_dataset(
        db, name=payload.name.strip(), source=_normalize_dataset_source(payload.source), task=payload.task, items=items)
    return _detail(db, dataset)


@router.post("/import", response_model=GoldenDatasetDetailOut, status_code=201)
def import_dataset(payload: GoldenDatasetImport, db: Session = Depends(get_db)):
    dataset = storage.create_dataset(
        db, name=payload.name.strip(), source=payload.source.strip() if payload.source else f"import:{payload.format}",
        task=payload.task, items=_items_in(payload))
    return _detail(db, dataset)


@router.get("/{dataset_id}", response_model=GoldenDatasetDetailOut)
def get_dataset(dataset_id: int, db: Session = Depends(get_db)):
    dataset = storage.get_dataset(db, dataset_id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    return _detail(db, dataset)


@router.patch("/{dataset_id}", response_model=GoldenDatasetDetailOut)
def set_dataset_task(dataset_id: int, payload: GoldenDatasetTaskIn, db: Session = Depends(get_db)):
    """Say what an own dataset tests. Sets from before version 2 do not record it."""
    dataset = storage.get_dataset(db, dataset_id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")
    if storage.built_in_dataset_ids(db, dataset_id):
        raise HTTPException(status_code=400, detail="The task of a built-in dataset cannot be changed. Copy it first.")
    _check(payload.task, [{"context": item.context} for item in storage.get_dataset_items(db, dataset_id)])
    dataset.task = payload.task
    db.commit()
    return _detail(db, dataset)


@router.delete("/{dataset_id}")
def delete_dataset(dataset_id: int, db: Session = Depends(get_db)):
    dataset = storage.get_dataset(db, dataset_id)
    if not dataset:
        raise HTTPException(status_code=404, detail="Dataset not found")

    if storage.built_in_dataset_ids(db, dataset_id):
        raise HTTPException(status_code=400, detail="Built-in datasets cannot be deleted.")

    if used := storage.runs_per_dataset(db).get(dataset_id):
        raise HTTPException(status_code=400, detail=(
            f"It was used in {used} run{'' if used == 1 else 's'}, so it cannot be deleted. Those runs would lose their questions."))

    deleted = storage.delete_dataset(db, dataset_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Dataset not found")

    return {"id": dataset_id, "name": dataset.name}
