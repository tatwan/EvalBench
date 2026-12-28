from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.database import get_db
from backend.models import Answer, EvalRun
from backend.schemas import DecisionIn, DecisionOut
from backend.services import answers

router = APIRouter(prefix="/api/answers", tags=["answers"])


def _answer_to_settle(db: Session, answer_id: int) -> Answer:
    answer = db.get(Answer, answer_id)
    run = db.get(EvalRun, answer.run_id) if answer else None
    if not run:
        raise HTTPException(status_code=404, detail="Answer not found")
    if answers.is_going(run):
        raise HTTPException(status_code=409, detail="This run is still going. Its answers can be settled when it ends.")
    if answers.task_of_run(run) in answers.TASKS_WITHOUT_A_PICK:
        raise HTTPException(status_code=400, detail="This task has no right or wrong answers.")
    if answer.status == "failed":
        raise HTTPException(status_code=400, detail="The model did not answer this question, so there is nothing to settle.")
    if answer.trial:
        raise HTTPException(status_code=400, detail="Only the first attempt decides, so only that one can be settled.")
    return answer


def _decided(db: Session, answer_id: int) -> DecisionOut:
    check = answers.decision(db, answer_id)
    if not check:
        return DecisionOut(answer_id=answer_id, result="unchecked")
    return DecisionOut(answer_id=answer_id, result=check.result, decided_by=check.decided_by, found=check.found,
                       reason=check.reason or "")


@router.put("/{answer_id}/decision", response_model=DecisionOut)
def settle(answer_id: int, payload: DecisionIn, db: Session = Depends(get_db)):
    """Your own right or wrong. It beats the rule until you undo it."""
    answers.settle(db, _answer_to_settle(db, answer_id).id, payload.result)
    return _decided(db, answer_id)


@router.delete("/{answer_id}/decision", response_model=DecisionOut)
def undo(answer_id: int, db: Session = Depends(get_db)):
    answers.unsettle(db, _answer_to_settle(db, answer_id).id)
    return _decided(db, answer_id)
