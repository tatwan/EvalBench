from contextlib import aclosing
from typing import Annotated
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response, StreamingResponse
from sqlalchemy.orm import Session, sessionmaker
import asyncio
import json

from backend.database import get_db
from backend.scoring import bertscore, code_sandbox
from backend.scoring.llm_judge import get_judge_model_name, judge_is_enabled, try_judge
from backend.services import answers, export, judging, progress, providers, run_sheet, storage
from backend.services.eval_runner import NO_SANDBOX, TASK_METRICS, is_judged, judge_scores_for, run_eval
from backend.services.generate import PROMPT_VERSION
from backend.services.task_info import task_of
from backend.services.ollama import kind_of, list_models
from backend.schemas import (
    EvalRunConfig, EvalRunCreate, EvalRunOut, ItemAnswers, JudgeFacts, NewRunFacts, RunSheet, RunSummary, VerdictOut,
)
from backend import models as db_models

router = APIRouter(prefix="/api/eval-runs", tags=["eval-runs"])


def _judge_now(db: Session) -> tuple[str | None, str | None]:
    """The judge from Settings and its company, or nothing when it is off."""
    ref = get_judge_model_name(db) if judge_is_enabled(db) else None
    return ref, providers.split(ref)[0] if ref else None


async def _why_no_judge(db: Session, ref: str, in_ollama: list[dict] | None) -> str | None:
    """Tries the judge with one tiny question before a run counts on it. Costs a little when it is in the cloud."""
    provider, name = providers.split(ref)
    if provider == "ollama":
        if in_ollama is None:
            return providers.explain(provider, None).message
        here = {m.get("name", "") for m in in_ollama}
        return None if name in here or f"{name}:latest" in here else f"{name} is not on this computer."
    judged = await asyncio.to_thread(try_judge, db, ref)
    if judged.score is not None:
        return None
    return judged.problem.message if judged.problem else judged.rationale


@router.get("", response_model=list[EvalRunOut])
def list_eval_runs(db: Session = Depends(get_db)):
    return storage.get_all_eval_runs(db)


def _why_not_these(db: Session, payload: EvalRunCreate, in_ollama: list[dict] | None) -> str | None:
    """Models that cannot do this task. A model that is only missing from Ollama is no reason: it gets no score, and the run says so."""
    local = [(m.name, m.family) for m in db.query(db_models.Model).filter(db_models.Model.id.in_(payload.model_ids))]
    if len(local) < len(set(payload.model_ids)):
        return "One of these models is no longer here. Reload the page and choose again."
    abilities = {m.get("name"): m.get("capabilities") for m in in_ollama or []}
    wanted = "embeddings" if payload.task_type == "embedding" else "answers"
    for name, family in [*local, *((providers.shown(name), "cloud") for name in payload.cloud_models)]:
        if kind_of(name, family, abilities.get(name)) != wanted:
            short = name.removesuffix(":latest")
            if wanted == "answers":
                return f"{short} finds text and does not write answers, so it cannot do this task."
            return f"{short} writes answers and does not find text by meaning, so it cannot do this task."
    return None


@router.post("", response_model=EvalRunOut, status_code=201)
async def create_eval_run(
    payload: EvalRunCreate,
    db: Session = Depends(get_db),
):
    if not payload.model_ids and not payload.cloud_models:
        raise HTTPException(status_code=400, detail="At least one local or cloud model must be selected")

    payload.cloud_models = [providers.from_before(name) for name in payload.cloud_models]
    if unknown := [name for name in payload.cloud_models if providers.split(name)[0] == "ollama"]:
        raise HTTPException(status_code=400, detail=f"{unknown[0]} does not say which company it is from. Choose it again.")
    in_ollama = await list_models()
    if problem := _why_not_these(db, payload, in_ollama):
        raise HTTPException(status_code=400, detail=problem)

    dataset_item_count: int | None = None
    if payload.dataset_id is not None:
        dataset = storage.get_dataset(db, payload.dataset_id)
        if not dataset:
            raise HTTPException(status_code=400, detail="Selected dataset does not exist")
        task = task_of(dataset.name, dataset.source) if dataset.task is None else dataset.task
        if task and task != payload.task_type:
            raise HTTPException(status_code=400, detail="These questions were made for another task, so the answers could not be checked.")
        dataset_items = storage.get_dataset_items(db, payload.dataset_id)
        dataset_item_count = len(dataset_items)
        if dataset_item_count == 0:
            raise HTTPException(status_code=400, detail="Selected dataset contains no items")

    judge_model, judge_provider = _judge_now(db) if payload.use_judge else (None, None)
    if judge_model and is_judged(payload.task_type):
        if problem := await _why_no_judge(db, judge_model, in_ollama):
            raise HTTPException(status_code=409, detail=f"The judge cannot score now. {problem}")

    config = EvalRunConfig(
        model_ids=payload.model_ids,
        cloud_models=payload.cloud_models,
        task_type=payload.task_type,
        dataset_id=payload.dataset_id,
        dataset_item_count=dataset_item_count,
        benchmark_keys=payload.benchmark_keys or [payload.task_type],
        bar=payload.bar,
        use_judge=payload.use_judge,
        judge_model=judge_model,
        judge_provider=judge_provider,
    ).model_dump(by_alias=True, exclude_none=True)
    run = storage.create_eval_run(db, config)
    # Launch the runner as an independent task so long-running evals do not
    # rely on FastAPI BackgroundTasks semantics.
    asyncio.create_task(run_eval(run.id))
    return run


async def installed_names() -> set[str] | None:
    """What Ollama has now, or None when it is off."""
    found = await list_models()
    return None if found is None else {m.get("name", "") for m in found}


Installed = Annotated[set[str] | None, Depends(installed_names)]


# These two come before /{run_id}, which would take their names for a number.
@router.get("/facts", response_model=NewRunFacts)
def get_facts(db: Session = Depends(get_db)):
    """What someone should know before starting a run."""
    judge = None
    ref, provider = _judge_now(db)
    if ref:
        judge = JudgeFacts(model=providers.shown(ref), ref=ref, provider=None if provider == "ollama" else provider, problem=judging.not_ready(db))
    return NewRunFacts(
        code_problem=None if code_sandbox.available() else NO_SANDBOX, judge=judge,
        judged_tasks=[task for task in TASK_METRICS if is_judged(task)],
        judge_requests={task: len(judge_scores_for(task)) for task in TASK_METRICS if is_judged(task)},
        summaries_download=bertscore.needs_download())


@router.get("/summaries", response_model=list[RunSummary])
def get_summaries(db: Session = Depends(get_db)):
    """Every run in short, newest first, each with its verdict."""
    return run_sheet.summaries(db)


@router.get("/{run_id}/sheet", response_model=RunSheet)
def get_sheet(run_id: int, installed: Installed, db: Session = Depends(get_db)):
    """One run in one piece: its models, its questions, and what became of every answer."""
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    return run_sheet.sheet(db, run, installed)


@router.get("/{run_id}/items/{item_id}", response_model=ItemAnswers)
def get_item_answers(run_id: int, item_id: int, db: Session = Depends(get_db)):
    """One question with every model's answer in full."""
    run = storage.get_eval_run(db, run_id)
    found = run_sheet.item_answers(db, run, item_id) if run else None
    if not found:
        raise HTTPException(status_code=404, detail="This run has no such question")
    return found


@router.get("/{run_id}", response_model=EvalRunOut)
def get_eval_run(run_id: int, db: Session = Depends(get_db)):
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    return run


@router.get("/{run_id}/export")
def export_eval_run(
    run_id: int,
    format: str = Query(default="json", pattern="^(json|csv|md)$"),
    db: Session = Depends(get_db),
):
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    media_type, write = export.FORMATS[format]
    return Response(write(db, run), media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename=eval_run_{run_id}.{format}"})


@router.post("/{run_id}/cancel", response_model=EvalRunOut)
def cancel_eval_run(run_id: int, db: Session = Depends(get_db)):
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    if run.status in {"completed", "failed", "cancelled"}:
        return {
            "id": run.id,
            "timestamp": run.timestamp,
            "config_json": run.config_json,
            "status": run.status,
        }

    run.status = "cancel_requested"
    config = dict(run.config_json or {})
    config["cancelRequested"] = True
    run.config_json = config
    response_payload = {
        "id": run.id,
        "timestamp": run.timestamp,
        "config_json": config,
        "status": run.status,
    }
    db.commit()
    return response_payload


@router.post("/{run_id}/retry", response_model=EvalRunOut)
async def retry_eval_run(run_id: int, db: Session = Depends(get_db)):
    """Ask again only what has no answer. Refused when the new answers could not be compared with the ones it has."""
    # First, because nothing may happen between looking at the run and marking it.
    in_ollama = await list_models()
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    if problem := _why_not_again(db, run, in_ollama):
        raise HTTPException(status_code=409, detail=problem)
    run.status = "pending"
    run.config_json = {**(run.config_json or {}), "cancelRequested": False, "progressPhase": "warming_up",
                       "progressMessage": "Trying again what has no answer."}
    db.commit()
    asyncio.create_task(run_eval(run_id, only_missing=True))
    return run


@router.post("/{run_id}/judge", status_code=202)
async def judge_saved_answers(run_id: int, db: Session = Depends(get_db)):
    """Ask the judge about answers that are saved and have no scores yet. No other model is asked."""
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    if judging.job_of(run_id):
        raise HTTPException(status_code=409, detail="The judge is at work on this run already.")
    if problem := judging.why_not(db, run):
        raise HTTPException(status_code=409, detail=problem)
    asyncio.create_task(judging.judge_saved(run_id))
    return {"started": True}


@router.delete("/{run_id}/judge")
def stop_judging(run_id: int):
    """The request that is on its way is still answered, and its score kept."""
    judging.stop(run_id)
    return {"stopping": True}


def _why_not_again(db: Session, run: db_models.EvalRun, in_ollama: list[dict] | None) -> str | None:
    config = run.config_json or {}
    if answers.is_going(run):
        return "This run is still going."
    if judging.job_of(run.id):
        return "The judge is still scoring this run. Try again when it has finished."
    if config.get("evidence"):
        return "This is an old run, made under other rules. Start a new run with the same questions instead."
    if config.get("promptVersion", PROMPT_VERSION) != PROMPT_VERSION:
        return "Models are asked differently now, so new answers would not compare. Start a new run instead."
    contenders = answers.contenders_for_run(db, run)
    pairs = {(c.model_id, item_id) for c in contenders for item_id in c.results}
    missing = answers.missing_pairs(db, run, pairs)
    if pairs and not missing:
        return "This run has every answer already."

    waiting = {model_id for model_id, _ in missing}
    local = {c.model_id: c.name for c in contenders if not c.cloud and (c.model_id in waiting or not pairs)}
    if local and in_ollama is None:
        return "Ollama is not running. Start it, then try again."
    now = {m.get("name"): m.get("digest") for m in in_ollama or []}
    kept = db.query(db_models.Answer.model_id, db_models.Answer.item_id, db_models.Answer.model_digest).filter_by(run_id=run.id, trial=0)
    changed = sorted({
        local[model_id] for model_id, item_id, digest in kept
        if model_id in local and (model_id, item_id) not in missing and digest and now.get(local[model_id], digest) != digest})
    if changed:
        names = " and ".join(changed)
        return (f"{names} {'has' if len(changed) == 1 else 'have'} been updated since this run, so the answers would come from "
                "two versions. Start a new run instead.")
    return None


@router.get("/{run_id}/progress")
async def get_eval_progress(run_id: int, db: Session = Depends(get_db)):
    """
    SSE endpoint — streams progress events for a running eval.
    Connect with EventSource('/api/eval-runs/:id/progress'). The first event is "watching": read the run then.
    """
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")

    sessions = sessionmaker(bind=db.get_bind())  # the request's own session is closed while this streams

    def ended() -> str | None:
        with sessions() as own:
            now = storage.get_eval_run(own, run_id)
            if not now:
                return "failed"  # deleted meanwhile
            return None if answers.is_going(now) else now.status

    async def event_generator():
        async with aclosing(progress.watch(run_id, ended)) as events:
            async for event in events:
                yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/{run_id}/verdict", response_model=VerdictOut)
def get_verdict(
    run_id: int, max_gb: float | None = Query(default=None, gt=0), db: Session = Depends(get_db),
    model_ids: Annotated[list[int] | None, Query()] = None,
):
    """Which local model to use, optionally among those up to max_gb or only the given ones. The page writes the sentence."""
    run = storage.get_eval_run(db, run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Eval run not found")
    return VerdictOut.model_validate(
        answers.verdict_for_run(run, answers.contenders_for_run(db, run), max_gb, model_ids))
