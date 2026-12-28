from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import EvalRun
from backend.routers.eval_runs import Installed
from backend.schemas import ComparisonOut, VerdictOut
from backend.services import run_sheet, storage

router = APIRouter(prefix="/api/comparison", tags=["comparison"])

RunAndModel = Annotated[str, Query(pattern=r"^\d{1,9}:\d{1,9}$", description="run id, a colon, model id")]


def _find(db: Session, which: str) -> tuple[EvalRun, int]:
    run_id, model_id = map(int, which.split(":"))
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"There is no run {run_id}")
    return run, model_id


@router.get("", response_model=ComparisonOut)
def compare(
    a: RunAndModel, b: RunAndModel, installed: Installed, max_gb: float | None = Query(default=None, gt=0),
    db: Session = Depends(get_db),
):
    """Two models on the same questions, from one run or two. The bar is that of run a."""
    try:
        found = run_sheet.compare(db, _find(db, a), _find(db, b), installed, max_gb)
    except run_sheet.CannotCompare as problem:
        raise HTTPException(status_code=409, detail=str(problem)) from problem
    if not found:
        raise HTTPException(status_code=404, detail="That model was not in that run")
    sheet, verdict = found
    return ComparisonOut(sheet=sheet, verdict=VerdictOut.model_validate(verdict))
