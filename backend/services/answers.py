"""
Save and read what models said, and the decisions about it, kept apart.

An answer never changes. Decisions are only ever added, so a rule can be
improved, or a person can overrule it, without losing what was there before.
"""
from typing import Iterable, Literal

from sqlalchemy.orm import Session

from backend.models import Answer, CheckRow, EvalRun, GoldenItem, Model
from backend.scoring.answer_check import RULE_VERSION, Result
from backend.scoring.verdict import Contender

CORRECT = "correct"  # the check that says whether an answer is right
STATUSES = ("answered", "failed", "cut_off")


def save_answer(db: Session, **fields) -> Answer:
    if fields.get("status") not in STATUSES:
        raise ValueError(f"Unknown answer status: {fields.get('status')!r}")
    answer = Answer(**fields)
    db.add(answer)
    db.commit()
    return answer


def add_check(
    db: Session, answer_id: int, name: str, decided_by: str, result: Result,
    score: float | None = None, reason: str = "", found: str | None = None,
) -> CheckRow:
    check = CheckRow(
        answer_id=answer_id, name=name, decided_by=decided_by, result=result, score=score,
        reason=reason, found=found, rule_version=RULE_VERSION if decided_by == "rule" else None,
    )
    db.add(check)
    db.commit()
    return check


def settle(db: Session, answer_id: int, result: Literal["right", "wrong"]) -> CheckRow:
    """Your own decision. It beats the rule until you undo it."""
    if result not in ("right", "wrong"):
        raise ValueError(f"An answer can be settled as right or wrong, not {result!r}")
    return add_check(db, answer_id, CORRECT, "you", result, reason="You decided this.")


def unsettle(db: Session, answer_id: int) -> None:
    db.query(CheckRow).filter_by(answer_id=answer_id, name=CORRECT, decided_by="you").delete()
    db.commit()


def _deciding(checks: Iterable[CheckRow]) -> CheckRow | None:
    """The newest of yours, else the newest rule. A judge never decides."""
    for who in ("you", "rule"):
        theirs = [c for c in checks if c.decided_by == who]
        if theirs:
            return max(theirs, key=lambda c: c.id)
    return None


def decision(db: Session, answer_id: int) -> CheckRow | None:
    return _deciding(db.query(CheckRow).filter_by(answer_id=answer_id, name=CORRECT).all())


def decisions_for_run(db: Session, run_id: int) -> dict[int, CheckRow]:
    """decision() for every answer in a run, in one query. Undecided answers are left out."""
    rows = (
        db.query(CheckRow).join(Answer, CheckRow.answer_id == Answer.id)
        .filter(Answer.run_id == run_id, CheckRow.name == CORRECT).all()
    )
    grouped: dict[int, list[CheckRow]] = {}
    for row in rows:
        grouped.setdefault(row.answer_id, []).append(row)
    return {answer_id: found for answer_id, checks in grouped.items() if (found := _deciding(checks))}


def contenders_for_run(db: Session, run: EvalRun) -> list[Contender]:
    """
    Every model in the run with its decision on every question of the run's dataset.
    A question with no decision is None, which leaves that model without a score.
    """
    config = run.config_json or {}
    answers = db.query(Answer).filter_by(run_id=run.id, trial=0).all()
    decided = decisions_for_run(db, run.id)
    results = {(a.model_id, a.item_id): decided[a.id].result for a in answers if a.id in decided}
    items = {i for (i,) in db.query(GoldenItem.id).filter_by(dataset_id=config.get("datasetId"))}
    items |= {a.item_id for a in answers}

    models = db.query(Model).filter(
        Model.id.in_([*config.get("modelIds", []), *(a.model_id for a in answers)])
        | Model.name.in_(config.get("cloudModels", []))
    ).order_by(Model.id).all()
    out = []
    for model in models:
        speeds = [a.tokens_per_second for a in answers if a.model_id == model.id and a.tokens_per_second]
        out.append(Contender(
            model_id=model.id, name=model.name, size_gb=model.size_gb or None,
            tps=sum(speeds) / len(speeds) if speeds else None, cloud=model.family == "cloud",
            results={i: results.get((model.id, i)) for i in sorted(items)},
        ))
    return out
