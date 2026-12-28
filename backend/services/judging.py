"""
Ask the judge, during a run or later about answers that are saved.

A judge's scores stand beside the result and never decide it. It is asked only for scores
that an answer does not have, and no longer once a failure shows that asking is of no use.
"""
import asyncio
import logging
from dataclasses import dataclass
from typing import Callable

from sqlalchemy.orm import Session

from backend.models import Answer, CheckRow, EvalRun, GoldenItem
from backend.services import answers, eval_runner, providers

logger = logging.getLogger(__name__)


@dataclass
class Job:
    total: int
    done: int = 0
    stop: bool = False


_jobs: dict[int, Job] = {}  # runs whose saved answers are being judged now


def job_of(run_id: int) -> Job | None:
    return _jobs.get(run_id)


def stop(run_id: int) -> None:
    if job := _jobs.get(run_id):
        job.stop = True


def missing_scores(db: Session, run: EvalRun) -> dict[int, list[str]]:
    """Answer id -> the judge's scores it lacks. An answer that failed has nothing to judge."""
    names = eval_runner.judge_scores_for(answers.task_of_run(run))
    here = {a_id: set() for (a_id,) in db.query(Answer.id).filter(Answer.run_id == run.id, Answer.trial == 0, Answer.status != "failed").order_by(Answer.id)}
    for answer_id, name in db.query(CheckRow.answer_id, CheckRow.name).join(Answer, CheckRow.answer_id == Answer.id).filter(
            Answer.run_id == run.id, CheckRow.decided_by == "judge", CheckRow.score.isnot(None)):
        if answer_id in here:
            here[answer_id].add(name)
    return {answer_id: lacks for answer_id, has in here.items() if (lacks := [n for n in names if n not in has])}


def _has_scores(db: Session, run: EvalRun) -> bool:
    return db.query(CheckRow.id).join(Answer, CheckRow.answer_id == Answer.id).filter(
        Answer.run_id == run.id, CheckRow.decided_by == "judge", CheckRow.score.isnot(None)).first() is not None


def not_ready(db: Session) -> str | None:
    """Why the judge from Settings cannot be asked, as far as can be told without asking it."""
    ref = eval_runner.get_judge_model_name(db)
    if not eval_runner.judge_is_enabled(db) or not ref:
        return "No judge is on. You can choose one in Settings."
    provider, _ = providers.split(ref)
    if provider in providers.PROVIDERS:
        known = providers.known(db, provider)
        if known.state in ("no_key", "refused", "no_credit", "not_allowed"):
            return known.message
    return None


def why_not(db: Session, run: EvalRun) -> str | None:
    """Why the saved answers of this run cannot be judged now, or None when they can."""
    if answers.is_going(run):
        return "This run is still going."
    if (run.config_json or {}).get("evidence"):
        return "This is an old run, made under other rules."
    if not eval_runner.is_judged(answers.task_of_run(run)):
        return "A judge has nothing to score in this task."
    if not missing_scores(db, run):
        return "Every answer has its scores already."
    if problem := not_ready(db):
        return problem
    before, now = (run.config_json or {}).get("judgeModel"), eval_runner.get_judge_model_name(db)
    if before and providers.from_before(before) != now and _has_scores(db, run):
        name = providers.shown(providers.from_before(before))
        return f"Some of these answers were scored by {name}, and scores from two judges do not compare. Choose {name} in Settings to finish them."
    return None


async def judge_saved(run_id: int) -> None:
    """Runs beside everything else. The run keeps its status, and every score is saved as it comes."""
    if run_id in _jobs:
        return
    job = _jobs[run_id] = Job(0)
    db = eval_runner.SessionLocal()
    try:
        run = db.get(EvalRun, run_id)
        if not run or why_not(db, run):
            return
        began, task, ref = run.timestamp, answers.task_of_run(run), eval_runner.get_judge_model_name(db)
        todo = missing_scores(db, run)
        job.total = sum(map(len, todo.values()))
        watch = eval_runner.JudgeWatch(db, ref)

        def is_here() -> bool:
            found = db.query(EvalRun.timestamp).filter_by(id=run_id).first()
            return bool(found) and found.timestamp == began

        def note(**changes) -> None:
            row = db.query(EvalRun).filter_by(id=run_id, timestamp=began).first()
            if row:
                db.refresh(row)
                row.config_json = {**(row.config_json or {}), **changes}
                db.commit()

        note(judgeProblem=None)
        for answer_id, names in todo.items():
            answer = db.get(Answer, answer_id)
            item = db.get(GoldenItem, answer.item_id) if answer else None
            if not answer or not item:
                return
            asks = eval_runner.judge_asks(db, task, item, answer.text or "", ref)
            for name in names:
                if job.stop or not is_here():
                    return
                judged = await asyncio.to_thread(asks[name])
                if not is_here():
                    return  # deleted while the judge was thinking
                db.query(CheckRow).filter_by(answer_id=answer_id, name=name, decided_by="judge").filter(CheckRow.score.is_(None)).delete()
                answers.add_check(db, answer_id, name, "judge", "unchecked", score=judged.score, reason=judged.rationale)
                job.done += 1
                if judged.score is not None:
                    note(useJudge=True, judgeModel=ref, judgeProvider=providers.split(ref)[0], judgeSkipped=False, judgeSkipReason=None)
                if problem := watch.saw(judged):
                    note(judgeProblem=problem)
                if watch.gave_up:
                    return
    except Exception:
        logger.exception("The saved answers of run %s could not be judged", run_id)
        db.rollback()
    finally:
        _jobs.pop(run_id, None)
        db.close()
