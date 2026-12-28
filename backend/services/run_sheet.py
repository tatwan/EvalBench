"""
Describe a run for the pages: the whole run, one question, or every run in short.

Right and wrong come from the same results the verdict is worked out from, so the
grid and the sentence above it can never disagree. New runs keep their scores in
checks. Runs from before that keep them, and often the only text, in eval_results.
"""
import dataclasses
import re

from sqlalchemy.orm import Session

from backend.models import Answer, CheckRow, EvalResult, EvalRun, GoldenItem, Model
from backend.schemas import (
    FullItem, ItemAnswer, ItemAnswers, Judged, JudgeSheet, Measure, RunSheet, RunSummary, SheetCell, SheetItem, SheetModel, SummaryModel, VerdictOut,
)
from backend.scoring.verdict import Contender, Verdict
from backend.scoring.llm_judge import reason_of
from backend.services import answers, judging, providers, storage
from backend.services.answers import CORRECT, RunResults, is_going, task_of_run
from backend.services.eval_runner import JUDGE_OFF, get_judge_model_name, is_judged
from backend.services.ollama import is_installed
from backend.services.task_info import LEAD_SCORE, SCORE_WORDS, SCORES_SHOWN

QUESTION_CUT = 300
OLD_TEXT_CUT = 2000  # characters old runs kept of each answer
JUDGE_NOTES = "\n\n--- Judge Rationale ---"
NOT_READY = re.compile(r"Judge model '(.+)' is not ready, so .*")  # how runs before version 2 said it
JUDGE_SCORES = ("llm_", "faithfulness", "context_relevance")
# Runs upgraded before a reason was written down.
REASON_BY_TASK = {"rag": "never_shown", "safety": "open_questions"}

Pair = tuple[int, int]  # (model id, item id)


def size_limits(sizes: list[float]) -> list[float]:
    """Up to two limits that let some of these models through and not others."""
    useful: dict[int, float] = {}  # how many fit -> the smallest limit that does it
    for limit in (1, 2, 4, 8, 16, 32, 64):
        fit = sum(size <= limit for size in sizes)
        if 0 < fit < len(sizes):
            useful.setdefault(fit, limit)
    limits = sorted(useful.values())
    return limits if len(limits) <= 2 else [limits[0], limits[-1]]


# ── What is the same for one run and for all ──────────────

def _config(run: EvalRun) -> dict:
    return run.config_json or {}


def _about(run: EvalRun, titles: dict[int, str]) -> dict:
    config, task = _config(run), task_of_run(run)
    evidence = config.get("evidence")
    reason = config.get("evidenceReason") or (REASON_BY_TASK.get(task) if evidence == "invalid" else None)
    dataset_id = config.get("datasetId")
    return {
        "status": run.status, "phase": config.get("progressPhase"), "timestamp": run.timestamp, "task": task,
        "dataset_id": dataset_id, "dataset_title": titles.get(dataset_id, "Unknown questions"),
        "evidence": evidence, "evidence_reason": reason,
    }


def _speed_unit(run: EvalRun) -> str:
    return "texts" if task_of_run(run) == "embedding" else "tokens"


def summaries(db: Session) -> list[RunSummary]:
    runs, titles = storage.get_all_eval_runs(db), storage.dataset_titles(db)
    results = answers.results_for_runs(db, runs)
    return [RunSummary(
        id=run.id, **_about(run, titles),
        models=[SummaryModel(id=c.model_id, name=c.name, tps=c.tps, speed_unit=_speed_unit(run)) for c in results[run.id].contenders],
        verdict=VerdictOut.model_validate(answers.verdict_for_run(run, results[run.id].contenders)),
        duration_s=_config(run).get("durationSeconds"), pairs=results[run.id].pairs,
    ) for run in runs]


# ── Scores ────────────────────────────────────────────────

def scores_of(db: Session, run: EvalRun, has_answers: bool, item_id: int | None = None) -> dict[Pair, dict[str, float]]:
    """Every score of the first attempts that can be believed. They decide nothing."""
    config = _config(run)
    if config.get("evidence") == "invalid":
        return {}
    if has_answers and not config.get("evidence"):
        rows = (
            db.query(Answer.model_id, Answer.item_id, CheckRow.name, CheckRow.score)
            .join(CheckRow, CheckRow.answer_id == Answer.id)
            .filter(Answer.run_id == run.id, Answer.trial == 0, CheckRow.name != CORRECT, CheckRow.score.isnot(None))
            .order_by(CheckRow.id))
        if item_id is not None:
            rows = rows.filter(Answer.item_id == item_id)
    else:
        rows = db.query(EvalResult.model_id, EvalResult.item_id, EvalResult.metric_name, EvalResult.score).filter(
            EvalResult.run_id == run.id, EvalResult.error.is_(False), EvalResult.item_id.isnot(None)).order_by(EvalResult.id)
        if item_id is not None:
            rows = rows.filter(EvalResult.item_id == item_id)
    invalid = set(config.get("invalidMetrics") or [])
    found: dict[Pair, dict[str, float]] = {}
    for model_id, item, name, score in rows:
        if name not in invalid:
            found.setdefault((model_id, item), {})[name] = score
    return found


def _measures(task: str, scores: dict[Pair, dict[str, float]], model_ids: list[int]) -> list[Measure]:
    out = []
    for key in SCORES_SHOWN.get(task, ()):
        values = {}
        for model_id in model_ids:
            mine = [s[key] for (m, _), s in scores.items() if m == model_id and key in s]
            values[model_id] = sum(mine) / len(mine) if mine else None
        if any(v is not None for v in values.values()):
            label, help_ = SCORE_WORDS[key]
            out.append(Measure(key=key, label=label, help=help_, values=values))
    return out


# ── What has to be said ───────────────────────────────────

def _problems(run: EvalRun, contenders: list[Contender], statuses: dict[Pair, str], errors: dict[int, str]) -> list[str]:
    config, phase = _config(run), _config(run).get("progressPhase")
    if phase == "failed" and config.get("progressMessage"):
        return [config["progressMessage"]]
    scores_only = task_of_run(run) in answers.TASKS_WITHOUT_A_PICK
    out = []
    for c in contenders:
        total = len(c.results)
        failed = sum(statuses.get((c.model_id, i)) == "failed" for i in c.results)
        missing = sum((c.model_id, i) not in statuses for i in c.results)
        if failed:
            which = "any question" if failed == total else f"{failed} of {total} questions"
            effect = ", so it has no score." if not scores_only or failed == total else ". Its scores leave them out."
            reason = f" Reason: {errors[c.model_id]}" if errors.get(c.model_id) else ""
            out.append(f"{c.name} could not answer {which}{effect}{reason}")
        elif missing and not is_going(run):
            why = "EvalBench closed" if phase == "interrupted" else "The run was stopped"
            effect = "so its scores are not complete" if scores_only and missing < total else "so it has no score"
            out.append(f"{why} before {c.name} had finished, {effect}.")
    return out


def _notes(run: EvalRun, contenders: list[Contender], thinkers: set[int], unjudged: int) -> list[str]:
    return _judge_notes(run, unjudged) + _other_notes(run, contenders, thinkers)


def _judge_notes(run: EvalRun, unjudged: int) -> list[str]:
    config, out = _config(run), []
    if config.get("judgeSkipped"):
        reason = NOT_READY.sub(r"The judge, \1, was not ready.", config.get("judgeSkipReason") or JUDGE_OFF)
        out.append("The judge was off, so there are no judge scores." if reason == JUDGE_OFF
                   else f"There are no judge scores. {reason}")
    if unjudged:
        out.append(f"The judge could not score {unjudged} answer{'s' if unjudged > 1 else ''}, "
                   f"so {'they are' if unjudged > 1 else 'it is'} left out.")
    return out


def _other_notes(run: EvalRun, contenders: list[Contender], thinkers: set[int]) -> list[str]:
    config, out = _config(run), []
    names = {c.name for c in contenders}
    for name, refused in (config.get("refusedSettings") or {}).items():
        name = next((x for x in (providers.shown(name), providers.with_company(name)) if x in names), None)
        if name is None:
            continue
        out.append(f"{name} does not accept these settings: {', '.join(refused)}. Its answers may change from run to run.")
    out += [f"{c.name} always thinks before it answers, so it got more room and takes longer."
            for c in contenders if c.model_id in thinkers]
    return out


# ── The judge ─────────────────────────────────────────────

_STATUS = re.compile(r"Error code: (\d{3})")


def _earlier_failure(db: Session, run: EvalRun, provider: str) -> str | None:
    """Version 2.0.0 kept why its judge failed only beside each answer, in the company's words."""
    first = (db.query(CheckRow.reason).join(Answer, CheckRow.answer_id == Answer.id)
             .filter(Answer.run_id == run.id, CheckRow.decided_by == "judge", CheckRow.score.is_(None)).order_by(CheckRow.id).first())
    if not first or not first.reason:
        return None
    if status := _STATUS.search(first.reason):
        return providers.explain(provider, int(status[1]), {"error": {"message": first.reason}}).message
    return providers.without_keys(first.reason)[:300]


def _judge_sheet(db: Session, run: EvalRun, scores: dict[Pair, dict[str, float]], model_ids: list[int]) -> JudgeSheet | None:
    config, task = _config(run), task_of_run(run)
    if config.get("evidence") or is_going(run) or not is_judged(task):
        return None
    total = db.query(Answer.id).filter(Answer.run_id == run.id, Answer.trial == 0, Answer.status != "failed", Answer.model_id.in_(model_ids)).count()
    missing = judging.missing_scores(db, run)
    measures = [m for m in _measures(task, scores, model_ids) if m.key.startswith(JUDGE_SCORES)]
    job, scored = judging.job_of(run.id), total - len(missing)
    ref = providers.from_before(config["judgeModel"]) if config.get("judgeModel") else None
    state = "going" if job else "done" if total and not missing else "partly" if measures else "none"
    problem = None
    if state in ("none", "partly"):
        problem = config.get("judgeProblem")
        if not problem and config.get("judgeSkipped"):
            why = config.get("judgeSkipReason") or JUDGE_OFF
            problem = None if why == JUDGE_OFF else NOT_READY.sub(r"The judge, \1, was not ready.", why)
        elif not problem and ref:
            problem = _earlier_failure(db, run, providers.split(ref)[0])
    now = get_judge_model_name(db)
    provider = providers.split(now)[0] if now else None
    return JudgeSheet(
        state=state, model=providers.shown(ref) if ref and (measures or problem or job) else None, scored=scored, total=total,
        requests=sum(map(len, missing.values())), problem=problem, measures=measures,
        now=providers.shown(now) if now and not judging.not_ready(db) else None, provider=None if provider == "ollama" else provider,
        why_not=judging.why_not(db, run), done=job.done if job else 0, asking=job.total if job else 0)


# ── The whole run ─────────────────────────────────────────

def _result(run: EvalRun, decided: str | None, status: str | None) -> str:
    if decided and _config(run).get("evidence") != "invalid":
        return decided
    if status in (None, "failed"):
        return "none"
    # Between an answer and its check there is a moment when a run that is going has only the answer.
    being_checked = is_going(run) and task_of_run(run) not in answers.TASKS_WITHOUT_A_PICK
    return "none" if being_checked else "unchecked"


def _old_statuses(db: Session, run: EvalRun) -> dict[Pair, str]:
    """An old answer failed when none of its rows is a score. A judge that failed says nothing about the answer."""
    found: dict[Pair, str] = {}
    for model_id, item_id, name, error in db.query(
            EvalResult.model_id, EvalResult.item_id, EvalResult.metric_name, EvalResult.error).filter_by(run_id=run.id):
        if item_id is None:
            continue
        good = not error or name.startswith(JUDGE_SCORES)
        if good:
            found[(model_id, item_id)] = "answered"
        else:
            found.setdefault((model_id, item_id), "failed")
    return found


def sheet(db: Session, run: EvalRun, installed: set[str] | None, results: RunResults | None = None, compared: bool = False) -> RunSheet:
    """
    `results` may hold only some of the run's models. The rest are then not mentioned at all.
    `compared`: it becomes half of a comparison, where a judge's scores stand with the others.
    """
    results = results or answers.results_for_runs(db, [run])[run.id]
    contenders, config, task = results.contenders, _config(run), task_of_run(run)
    model_ids = [c.model_id for c in contenders]
    decided = answers.decisions_for_run(db, run.id)

    rows: dict[Pair, Answer] = {}
    errors: dict[int, str] = {}
    thinkers: set[int] = set()
    for a in db.query(Answer.id, Answer.model_id, Answer.item_id, Answer.status, Answer.settings).filter_by(run_id=run.id, trial=0):
        rows[(a.model_id, a.item_id)] = a
        settings = a.settings or {}
        if a.status == "failed" and settings.get("error"):
            errors.setdefault(a.model_id, settings["error"])
        if settings.get("always_thinks"):
            thinkers.add(a.model_id)
    statuses = {pair: a.status for pair, a in rows.items()} if results.has_answers else _old_statuses(db, run)

    scores = scores_of(db, run, results.has_answers)
    measures = _measures(task, scores, model_ids)
    judge = None if compared else _judge_sheet(db, run, scores, model_ids)
    if judge:
        measures = [m for m in measures if not m.key.startswith(JUDGE_SCORES)]
    lead = next((m for m in measures if m.key == LEAD_SCORE.get(task)), None)

    cells = []
    for c in contenders:
        for item_id, result in c.results.items():
            pair = (c.model_id, item_id)
            answer = rows.get(pair)
            check = decided.get(answer.id) if answer else None
            cells.append(SheetCell(
                model_id=c.model_id, item_id=item_id, answer_id=answer.id if answer else None,
                result=_result(run, result, statuses.get(pair)), found=check.found if check else None,
                decided_by=check.decided_by if check else None, cut_off=statuses.get(pair) == "cut_off", failed=statuses.get(pair) == "failed",
                score=scores.get(pair, {}).get(lead.key) if lead else None))

    item_ids = list(contenders[0].results) if contenders else []
    items = db.query(GoldenItem.id, GoldenItem.input, GoldenItem.expected_output).filter(GoldenItem.id.in_(item_ids)).order_by(GoldenItem.id)
    unjudged = 0 if config.get("evidence") else (
        db.query(CheckRow.answer_id).join(Answer, CheckRow.answer_id == Answer.id)
        .filter(Answer.run_id == run.id, Answer.model_id.in_(model_ids),
                CheckRow.decided_by == "judge", CheckRow.score.is_(None))
        .distinct().count())
    refs = {m.id: providers.ref_of(m.name, m.family) for m in db.query(Model).filter(Model.id.in_(model_ids), Model.family == "cloud")}
    return RunSheet(
        run_id=run.id, **_about(run, storage.dataset_titles(db, config.get("datasetId"))),
        size_limits=size_limits([c.size_gb for c in contenders if c.size_gb and not c.cloud]),
        models=[SheetModel(
            id=c.model_id, run_id=run.id, name=c.name, size_gb=c.size_gb, tps=c.tps, speed_unit=_speed_unit(run), cloud=c.cloud, ref=refs.get(c.model_id),
            installed=is_installed(c.name, "cloud" if c.cloud else None, installed), thinks_first=c.model_id in thinkers,
        ) for c in contenders],
        items=[SheetItem(id=id_, question=question[:QUESTION_CUT], expected=expected) for id_, question, expected in items],
        cells=cells, lead=lead, measures=measures,
        problems=_problems(run, contenders, statuses, errors), judge=judge,
        notes=_other_notes(run, contenders, thinkers) if judge else _notes(run, contenders, thinkers, unjudged))


# ── Two models, from one run or two ───────────────────────

class CannotCompare(ValueError):
    """Says in a sentence why the two would not be a fair comparison."""


def _why_not_comparable(a: EvalRun, b: EvalRun) -> str | None:
    for run in (a, b):
        config = _config(run)
        if config.get("evidence"):
            return f"Run {run.id} is an old run, made under other rules, so it cannot be compared. Run it again first."
        if is_going(run):
            return f"Run {run.id} is still going. Compare it when it ends."
        if config.get("progressPhase") == "interrupted":
            return f"Run {run.id} was interrupted. Try it again first."
    if a.id == b.id:
        return None
    first, second = _config(a), _config(b)
    if first.get("datasetId") != second.get("datasetId"):
        return "These runs used different questions, so their scores do not compare."
    if task_of_run(a) != task_of_run(b):
        return "These runs were made for different tasks, so their scores do not compare."
    if first.get("promptVersion") != second.get("promptVersion"):
        return "In these runs the models were asked differently, so their scores do not compare."
    before, after = first.get("settings") or {}, second.get("settings") or {}
    if before != after:
        different = [name for name in {**before, **after} if before.get(name) != after.get(name)]
        return f"These runs used different settings: {', '.join(different)}. Their scores do not compare."
    return None


def compare(db: Session, a: tuple[EvalRun, int], b: tuple[EvalRun, int], installed: set[str] | None,
            max_gb: float | None = None) -> tuple[RunSheet, Verdict] | None:
    """The sheet and the verdict for two models, under the bar of the first run. None: a run has no such model."""
    results = answers.results_for_runs(db, list({run.id: run for run, _ in (a, b)}.values()))
    pair = [next((c for c in results[run.id].contenders if c.model_id == model_id), None) for run, model_id in (a, b)]
    if None in pair:
        return None
    if a[1] == b[1]:
        raise CannotCompare("Choose two different models.")
    if problem := _why_not_comparable(a[0], b[0]):
        raise CannotCompare(problem)

    first, second = (
        sheet(db, run, installed, dataclasses.replace(results[run.id], contenders=[c]), compared=True) for (run, _), c in zip((a, b), pair))
    measures: dict[str, Measure] = {}
    for one in (*first.measures, *second.measures):
        known = measures.setdefault(one.key, one.model_copy(update={"values": {c.model_id: None for c in pair}}))
        known.values.update(one.values)
    judges = [_config(run).get("judgeModel") for run, _ in (a, b)]
    judges = [providers.shown(providers.from_before(x)) for x in judges if x and any(k.startswith(JUDGE_SCORES) for k in measures)]
    others = []
    if len(set(judges)) == 2:
        others = [f"Two judges scored these runs, {judges[0]} and {judges[1]}, so their scores are left out."]
        measures = {k: v for k, v in measures.items() if not k.startswith(JUDGE_SCORES)}
    order = [key for key in SCORES_SHOWN.get(first.task, ()) if key in measures]
    both = first.model_copy(update={
        "size_limits": size_limits([c.size_gb for c in pair if c.size_gb and not c.cloud]),
        "models": first.models + second.models, "cells": first.cells + second.cells,
        "measures": [measures[key] for key in order], "lead": measures.get(LEAD_SCORE.get(first.task)),
        "problems": first.problems + second.problems, "notes": list(dict.fromkeys(first.notes + second.notes + others)),
    })
    return both, answers.verdict_for_run(a[0], pair, max_gb)


# ── One question ──────────────────────────────────────────

def _old_texts(db: Session, run: EvalRun, item_id: int) -> dict[int, str]:
    """The text old runs kept, without the judge's notes. A judge's row holds less of it, so it is the last choice."""
    rows = db.query(EvalResult.model_id, EvalResult.metric_name, EvalResult.raw_output).filter_by(run_id=run.id, item_id=item_id).all()
    found: dict[int, str] = {}
    for model_id, _, text in sorted(rows, key=lambda r: r.metric_name.startswith(JUDGE_SCORES)):
        found.setdefault(model_id, text or "")
    return found


def item_answers(db: Session, run: EvalRun, item_id: int) -> ItemAnswers | None:
    results = answers.results_for_runs(db, [run])[run.id]
    item = db.get(GoldenItem, item_id)
    if not item or not any(item_id in c.results for c in results.contenders):
        return None
    lead = LEAD_SCORE.get(task_of_run(run))
    scores = scores_of(db, run, results.has_answers, item_id)
    rows = {a.model_id: a for a in db.query(Answer).filter_by(run_id=run.id, item_id=item_id, trial=0)}
    old_texts = {} if results.has_answers else _old_texts(db, run, item_id)
    old_statuses = {} if results.has_answers else _old_statuses(db, run)
    is_old = bool(_config(run).get("evidence"))

    said: dict[int, dict[str, CheckRow]] = {}
    if not is_old:
        for row in db.query(CheckRow).filter(CheckRow.answer_id.in_([a.id for a in rows.values()]), CheckRow.decided_by == "judge",
                                             CheckRow.score.isnot(None)).order_by(CheckRow.id):
            said.setdefault(row.answer_id, {})[row.name] = row

    def judged(answer: Answer | None) -> list[Judged]:
        mine = said.get(answer.id, {}) if answer else {}
        return [Judged(key=key, label=SCORE_WORDS[key][0], score=round(mine[key].score * 4) + 1, reason=reason_of(mine[key].reason or ""))
                for key in SCORES_SHOWN.get(task_of_run(run), ()) if key in mine]

    out = []
    for c in results.contenders:
        answer = rows.get(c.model_id)
        check = answers.decision(db, answer.id) if answer else None
        text = (answer.text if answer else old_texts.get(c.model_id)) or ""
        status = answer.status if answer else old_statuses.get((c.model_id, item_id), "missing")
        if not answer and status == "failed":
            old_error, text = text, ""
        else:
            old_error = None
        reason = check.reason if check else ((answer.settings or {}).get("error") if answer else old_error)
        out.append(ItemAnswer(
            model_id=c.model_id, answer_id=answer.id if answer else None, text=text.split(JUDGE_NOTES)[0] if is_old else text,
            cut_short=is_old and len(text) == OLD_TEXT_CUT, status=status, output_tokens=answer.output_tokens if answer else None,
            result=_result(run, c.results[item_id], None if status == "missing" else status),
            found=check.found if check else None, reason=reason or "", decided_by=check.decided_by if check else None,
            judged=judged(answer),
            score=scores.get((c.model_id, item_id), {}).get(lead) if lead else None))
    return ItemAnswers(
        item=FullItem(id=item.id, question=item.input, expected=item.expected_output, context=item.context), answers=out)
