"""
Save and read what models said, and the decisions about it, kept apart.

An answer never changes. Decisions are only ever added, so a rule can be
improved, or a person can overrule it, without losing what was there before.
"""
import dataclasses
from typing import Iterable, Literal

from sqlalchemy.orm import Session

from backend.models import Answer, CheckRow, EvalResult, EvalRun, GoldenItem, Model
from backend.scoring.answer_check import RULE_VERSION, Result
from backend.services import providers
from backend.scoring.verdict import DEFAULT_BAR, Contender, Verdict, decide, scores_only

CORRECT = "correct"  # the check that says whether an answer is right
STATUSES = ("answered", "failed", "cut_off")
# These have no right or wrong answers yet, so they show scores and no pick.
TASKS_WITHOUT_A_PICK = {"summarization", "chat", "translation"}


def is_going(run: EvalRun) -> bool:
    return run.status not in ("completed", "failed", "cancelled")


def task_of_run(run: EvalRun) -> str:
    return str((run.config_json or {}).get("taskType", "qa")).lower()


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
    before = decision(db, answer_id)
    return add_check(db, answer_id, CORRECT, "you", result, reason="You decided this.", found=before.found if before else None)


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


def decisions_for_runs(db: Session, run_ids: Iterable[int]) -> dict[int, CheckRow]:
    """decision() for every answer in these runs, in one query. Undecided answers are left out."""
    rows = (
        db.query(CheckRow.id, CheckRow.answer_id, CheckRow.result, CheckRow.decided_by, CheckRow.found, CheckRow.reason)
        .join(Answer, CheckRow.answer_id == Answer.id)
        .filter(Answer.run_id.in_(run_ids), CheckRow.name == CORRECT).all()
    )
    grouped: dict[int, list[CheckRow]] = {}
    for row in rows:
        grouped.setdefault(row.answer_id, []).append(row)
    return {answer_id: found for answer_id, checks in grouped.items() if (found := _deciding(checks))}


def decisions_for_run(db: Session, run_id: int) -> dict[int, CheckRow]:
    return decisions_for_runs(db, [run_id])


@dataclasses.dataclass
class RunResults:
    """One run, in the form the verdict and the pages both use."""
    contenders: list[Contender]
    pairs: int      # how many answers there are, failed ones too
    has_answers: bool  # False: an old run, whose text and scores are in eval_results


def results_for_runs(db: Session, runs: list[EvalRun]) -> dict[int, RunResults]:
    """
    Every model in each run with its decision on every question of the run's dataset.
    A question with no decision is None, which leaves that model without a score.
    """
    run_ids = [r.id for r in runs]
    decided = decisions_for_runs(db, run_ids)
    results: dict[int, dict[tuple[int, int], str | None]] = {}  # run -> (model, item) -> decision
    speeds: dict[tuple[int, int], list[float]] = {}             # (run, model) -> tokens per second
    for a in db.query(Answer.id, Answer.run_id, Answer.model_id, Answer.item_id, Answer.tokens_per_second).filter(
            Answer.run_id.in_(run_ids), Answer.trial == 0):
        results.setdefault(a.run_id, {})[(a.model_id, a.item_id)] = decided[a.id].result if a.id in decided else None
        if a.tokens_per_second:
            speeds.setdefault((a.run_id, a.model_id), []).append(a.tokens_per_second)
    with_answers = set(results)

    # Runs from before answers were kept. Finding text was measured correctly even then.
    embedding = {r.id for r in runs if task_of_run(r) == "embedding"}
    old = [run_id for run_id in run_ids if run_id not in with_answers]
    rows = db.query(
        EvalResult.run_id, EvalResult.model_id, EvalResult.item_id, EvalResult.metric_name, EvalResult.score, EvalResult.error,
    ).filter(EvalResult.run_id.in_(old), EvalResult.item_id.isnot(None)) if old else []
    for r in rows:
        found = results.setdefault(r.run_id, {})
        found.setdefault((r.model_id, r.item_id), None)
        if r.error:
            continue
        if r.metric_name == "recall_at_1" and r.run_id in embedding:
            found[(r.model_id, r.item_id)] = "right" if r.score >= 1 else "wrong"
        elif r.metric_name == "tokens_per_second" and r.score:
            speeds.setdefault((r.run_id, r.model_id), []).append(r.score)

    datasets: dict[int, set[int]] = {}
    wanted = {(r.config_json or {}).get("datasetId") for r in runs} - {None}
    for item_id, dataset_id in db.query(GoldenItem.id, GoldenItem.dataset_id).filter(GoldenItem.dataset_id.in_(wanted)):
        datasets.setdefault(dataset_id, set()).add(item_id)
    models = db.query(Model).order_by(Model.id).all()

    out = {}
    for run in runs:
        config, found = run.config_json or {}, results.get(run.id, {})
        items = sorted(datasets.get(config.get("datasetId"), set()) | {item_id for _, item_id in found})
        ids = {*config.get("modelIds", []), *(model_id for model_id, _ in found)}
        cloud = {providers.from_before(name) for name in config.get("cloudModels", [])}
        out[run.id] = RunResults(
            contenders=[Contender(
                model_id=m.id, name=providers.shown(m.name) if m.family == "cloud" else m.name, size_gb=m.size_gb or None, tps=_mean(speeds.get((run.id, m.id))),
                cloud=m.family == "cloud", results={i: found.get((m.id, i)) for i in items},
            ) for m in models if m.id in ids or (m.family == "cloud" and providers.ref_of(m.name, m.family) in cloud)],
            pairs=len(found), has_answers=run.id in with_answers)
        _tell_apart(out[run.id].contenders, {m.id: m.name for m in models})
    return out


def _tell_apart(contenders: list[Contender], names: dict[int, str]) -> None:
    """Two companies can offer the same model."""
    for i, c in enumerate(contenders):
        if c.cloud and any(o.model_id != c.model_id and providers.shown(names[o.model_id]) == providers.shown(names[c.model_id]) for o in contenders):
            contenders[i] = dataclasses.replace(c, name=providers.with_company(names[c.model_id]))


def _mean(values: list[float] | None) -> float | None:
    return sum(values) / len(values) if values else None


def missing_pairs(db: Session, run: EvalRun, pairs: set[tuple[int, int]]) -> set[tuple[int, int]]:
    """
    Which of these (model id, item id) still need an answer. An answer with no decision counts as missing
    where one is due: the app closed before it was checked, and without it the model has no score.
    """
    needs_decision = task_of_run(run) not in TASKS_WITHOUT_A_PICK
    decided = decisions_for_run(db, run.id)
    kept = {(a.model_id, a.item_id) for a in db.query(Answer.id, Answer.model_id, Answer.item_id, Answer.status)
            .filter_by(run_id=run.id, trial=0) if a.status != "failed" and (a.id in decided or not needs_decision)}
    return pairs - kept


def contenders_for_run(db: Session, run: EvalRun) -> list[Contender]:
    return results_for_runs(db, [run])[run.id].contenders


def verdict_for_run(
    run: EvalRun, contenders: list[Contender], max_gb: float | None = None, model_ids: Iterable[int] | None = None,
) -> Verdict:
    """Which local model to use, optionally among those up to max_gb or only the given ones."""
    config = run.config_json or {}
    if model_ids is not None:
        wanted = set(model_ids)
        contenders = [c for c in contenders if c.model_id in wanted]
    # Old runs carry "evidence": no bar was set and models ran under different settings.
    if task_of_run(run) in TASKS_WITHOUT_A_PICK or config.get("evidence"):
        return scores_only(contenders)
    if is_going(run) or config.get("progressPhase") == "interrupted":
        contenders = [dataclasses.replace(c, results=dict.fromkeys(c.results)) for c in contenders]
    bar = config.get("bar")
    return decide(contenders, DEFAULT_BAR if bar is None else bar, max_gb)
