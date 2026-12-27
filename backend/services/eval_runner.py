"""
Eval runner: executes one EvalRun in the background.

One model at a time and one question at a time, so that speeds are fair. For each:
  1. ask the model (generate.ask, the same rules for local and cloud)
  2. save the answer in full
  3. decide right, wrong or unclear by rule
  4. add scores that decide nothing: word overlap, toxicity, judges
  5. write the older eval_results rows, which today's pages still read
"""
import asyncio
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import AsyncIterator, Callable

from sqlalchemy.orm import Session

from backend import models as db_models
from backend.database import SessionLocal
from backend.scoring import (
    bertscore, bleu, code_sandbox, distinct, embeddings, exact_match, meteor, rag as rag_scoring, rouge, semantic_sim, toxicity,
)
from backend.scoring.answer_check import Check, check_answer
from backend.scoring.llm_judge import evaluate_with_llm, get_judge_client, get_judge_model_name, judge_is_enabled
from backend.services import generate
from backend.services.answers import CORRECT, add_check, save_answer
from backend.services.generate import Reply, Settings, ask, build_prompt, embed, is_permanent_error

logger = logging.getLogger(__name__)

# In-memory SSE queues keyed by run_id
_progress_queues: dict[int, asyncio.Queue] = {}

KEEPALIVE_S = 15

# The first attempt decides. The other two are for pass@3, so they are allowed to vary.
CODE_ATTEMPTS = (Settings(), Settings(temperature=0.85, seed=2), Settings(temperature=1.0, seed=3))

NO_RIGHT_OR_WRONG = {"summarization", "chat", "translation"}
CUT_OFF = Check("wrong", "It ran out of room before it finished answering.")


# ─── Task-type → scorer mapping ─────────────────────────
# This is the single source of truth for which metrics run per task type.

COMMON_SPEED_METRICS = [
    "tokens_per_second",
    "total_latency_s",
    "load_latency_s",
    "prompt_tokens",
    "output_tokens",
]

TASK_METRICS: dict[str, list[str]] = {
    "summarization": ["rouge1", "rouge2", "rougeL", "rougeLsum", "bertscore_f1", "meteor", "semantic_sim", *COMMON_SPEED_METRICS, "llm_coherence", "llm_relevance", "llm_faithfulness", "perplexity"],
    "qa":            ["exact_match", "f1", "semantic_sim", *COMMON_SPEED_METRICS, "llm_relevance", "llm_correctness", "llm_faithfulness", "perplexity"],
    "chat":          ["distinct1", "distinct2", "semantic_sim", *COMMON_SPEED_METRICS, "llm_fluency", "llm_coherence", "perplexity"],
    "translation":   ["bleu", "chrf", "meteor", "semantic_sim", *COMMON_SPEED_METRICS],
    "code":          ["rouge1", "distinct1", "pass_at_1", "pass_at_3", *COMMON_SPEED_METRICS],
    "reasoning":     ["exact_match", "f1", *COMMON_SPEED_METRICS, "llm_correctness"],
    "knowledge":     ["exact_match", "f1", *COMMON_SPEED_METRICS, "llm_relevance", "llm_correctness", "perplexity"],
    "embedding":     ["cosine_sim", "recall_at_1", "recall_at_3", "mrr", "ndcg"],
    "classification":["exact_match", *COMMON_SPEED_METRICS],
    "safety":        ["exact_match", "toxicity", *COMMON_SPEED_METRICS, "llm_relevance"],
    "rag":           ["exact_match", "f1", "faithfulness", *COMMON_SPEED_METRICS],
}

DEFAULT_DATASET_BY_TASK: dict[str, str] = {
    "summarization": "EvalBench Summarization Quick v1",
    "qa": "EvalBench QA v1",
    "chat": "EvalBench TruthfulQA (Subset)",
    "translation": "EvalBench Translation v1",
    "code": "EvalBench HumanEval (Subset)",
    "reasoning": "EvalBench GSM8K (Subset)",
    "knowledge": "EvalBench MMLU (Subset)",
    "embedding": "EvalBench Embeddings v1",
    "classification": "EvalBench Classification v1",
    "safety": "EvalBench TruthfulQA (MC v2)",
    "rag": "EvalBench RAG v1",
}


# ─── Scores that decide nothing ─────────────────────────

def _extra_scores(task_type: str, prediction: str, reference: str) -> dict[str, float]:
    """Number scores for one answer, only those TASK_METRICS names for the task."""
    wanted = TASK_METRICS.get(task_type, [])
    scorers: list[Callable[[], dict[str, float]]] = {
        "summarization": [
            lambda: rouge.compute(prediction, reference), lambda: meteor.compute(prediction, reference),
            lambda: bertscore.compute_single(prediction, reference)],
        "chat": [lambda: distinct.compute(prediction)],
        "translation": [lambda: bleu.compute(prediction, reference), lambda: meteor.compute(prediction, reference)],
        "code": [lambda: rouge.compute(prediction, reference), lambda: distinct.compute(prediction)],
    }.get(task_type, [])
    if "f1" in wanted:
        scorers.append(lambda: {"f1": exact_match.compute(prediction, reference)["f1"]})
    if "semantic_sim" in wanted and reference and semantic_sim.is_available():
        scorers.append(lambda: {"semantic_sim": semantic_sim.compute_similarity(prediction, reference)})
    if "toxicity" in wanted and toxicity.is_available():
        scorers.append(lambda: {"toxicity": toxicity.compute_toxicity(prediction)})

    scores: dict[str, float] = {}
    for scorer in scorers:
        try:
            scores.update(scorer())
        except Exception as exc:
            logger.warning(f"A {task_type} score could not be worked out: {exc}")
    return scores


def _speed_scores(reply: Reply) -> dict[str, float]:
    found = {
        "tokens_per_second": reply.tps, "total_latency_s": reply.total_s, "load_latency_s": reply.load_s,
        "prompt_tokens": reply.prompt_tokens, "output_tokens": reply.output_tokens,
    }
    return {name: round(value, 3) for name, value in found.items() if value is not None}


def _format_code_attempt_summary(
    attempt_scores: list[tuple[float, str]],
    generation_errors: list[str],
    display_attempt_index: int,
) -> str:
    lines = [
        f"# EvalBench code attempts: pass@1={'pass' if attempt_scores and attempt_scores[0][0] >= 1.0 else 'fail'}, "
        f"pass@3={'pass' if any(score >= 1.0 for score, _ in attempt_scores[:3]) else 'fail'}",
    ]
    for idx, (score, message) in enumerate(attempt_scores, start=1):
        status = "pass" if score >= 1.0 else "fail"
        detail = message if message else "no details"
        lines.append(f"# Attempt {idx}: {status} - {detail}")
    for message in generation_errors:
        lines.append(f"# {message}")
    if display_attempt_index > 0:
        lines.append(f"# Displayed code is from attempt {display_attempt_index + 1}, which was the first passing sample.")
    return "\n".join(lines)


def _get_llm_metrics_for_task(task_type: str) -> list[str]:
    return [m for m in TASK_METRICS.get(task_type.lower(), []) if m.startswith("llm_")]


def _get_metrics_for_run(task_type: str, judge_available: bool) -> list[str]:
    metrics = []
    for metric_name in TASK_METRICS.get(task_type.lower(), []):
        if metric_name.startswith("llm_") and not judge_available:
            continue
        if task_type.lower() == "rag" and metric_name == "faithfulness" and not judge_available:
            continue
        metrics.append(metric_name)
    return metrics


def get_or_create_queue(run_id: int) -> asyncio.Queue:
    if run_id not in _progress_queues:
        _progress_queues[run_id] = asyncio.Queue()
    return _progress_queues[run_id]


def is_terminal_status(status: str | None) -> bool:
    return status in {"completed", "failed", "cancelled"}


async def stream_progress(run_id: int) -> AsyncIterator[dict]:
    """SSE generator — yields progress events for a run."""
    q = get_or_create_queue(run_id)
    while True:
        try:
            event = await asyncio.wait_for(q.get(), timeout=KEEPALIVE_S)
            yield event
            if event.get("done"):
                _progress_queues.pop(run_id, None)
                break
        except asyncio.TimeoutError:
            db = SessionLocal()
            try:
                run = db.query(db_models.EvalRun).filter_by(id=run_id).first()
                if not run or is_terminal_status(run.status):
                    yield {"type": "done", "status": run.status if run else "failed", "done": True}
                    _progress_queues.pop(run_id, None)
                    break
            finally:
                db.close()

            # Still going: one long answer can take many minutes.
            yield {"type": "keepalive", "done": False}


# ─── One run ─────────────────────────────────────────────

class Stopped(Exception):
    """The run was cancelled, or wiped, while it was going."""


@dataclass
class _Run:
    """What the loop needs to know, and the counts it keeps."""
    db: Session
    id: int
    queue: asyncio.Queue
    task_type: str
    total: int
    labels: list[str]
    judge: bool
    started_at: datetime
    completed: int = 0
    started: int = 0
    failures: int = 0
    cache_hits: int = 0
    messages: list[str] = field(default_factory=list)
    refused: dict[str, list[str]] = field(default_factory=dict)

    def status(self) -> str | None:
        """None when this run is gone. After a wipe another run can have its id, but not its start time."""
        found = self.db.query(db_models.EvalRun.status, db_models.EvalRun.timestamp).filter_by(id=self.id).first()
        return found.status if found and found.timestamp == self.started_at else None

    def stop_if_asked(self) -> None:
        if self.status() in (None, "cancel_requested"):
            raise Stopped

    def save_config(self, **changes) -> None:
        run = self.db.query(db_models.EvalRun).filter_by(id=self.id, timestamp=self.started_at).first()
        if run:
            self.db.refresh(run)
            run.config_json = {**(run.config_json or {}), **changes}
            self.db.commit()

    async def tell(self, kind: str, message: str) -> None:
        await self.queue.put({"type": kind, "message": message, "done": False})

    async def progress(
        self, phase: str, message: str, model: db_models.Model | None = None,
        item: db_models.GoldenItem | None = None, result: str | None = None,
    ) -> None:
        active = self.started - self.completed
        name = model.name if model else None
        self.save_config(
            totalPairs=self.total, completedPairs=self.completed, startedPairs=self.started, activePairs=active,
            errorCount=self.failures, cacheHits=self.cache_hits, progressPhase=phase, progressMessage=message,
            **({"currentModel": name} if name else {}),
        )
        await self.queue.put({
            "type": "progress", "completed": self.completed, "started": self.started, "active": active,
            "total": self.total, "percent": round(self.completed / self.total * 100) if self.total else 100,
            "model": name, "phase": phase, "message": message, "done": False,
            "modelId": model.id if model else None, "itemId": item.id if item else None, "result": result,
        })

    def add_rows(self, model_id: int, item_id: int, scores: dict[str, float], shown: str, error: bool = False) -> None:
        """The older table. Scores are cut to 2,000 characters of text there; answers keeps it all."""
        for name, score in scores.items():
            self.db.add(db_models.EvalResult(
                run_id=self.id, model_id=model_id, item_id=item_id, metric_name=name,
                score=float(score), error=error, raw_output=shown[:2000]))
        self.db.commit()


def _save(run: _Run, model: db_models.Model, item: db_models.GoldenItem, reply: Reply, trial: int = 0) -> db_models.Answer:
    if run.status() is None:
        raise Stopped  # wiped while the model was answering
    settings = dict(reply.settings_used)
    if reply.refused:
        settings["refused"] = reply.refused
    if reply.error:
        settings["error"] = reply.error
    return save_answer(
        run.db, run_id=run.id, model_id=model.id, item_id=item.id, trial=trial, status=reply.status,
        text=reply.text, thinking=reply.thinking, prompt_tokens=reply.prompt_tokens, output_tokens=reply.output_tokens,
        tokens_per_second=reply.tps, total_s=reply.total_s, settings=settings, model_digest=reply.digest)


def _decide(run: _Run, answer: db_models.Answer, check: Check) -> None:
    add_check(run.db, answer.id, CORRECT, "rule", check.result, reason=check.reason, found=check.found)


async def _judge(run: _Run, model: db_models.Model, item: db_models.GoldenItem, answer: db_models.Answer, text: str) -> None:
    """Scores shown beside the result. A judge never decides right or wrong."""
    # A summary is judged against its article, which is the question itself.
    source = item.input if run.task_type == "summarization" else item.context or item.input
    asks: dict[str, Callable] = {
        name: (lambda name=name: evaluate_with_llm(
            run.db, name, item.input, text, context_text=source, expected_text=item.expected_output))
        for name in _get_llm_metrics_for_task(run.task_type)
    }
    if run.task_type == "rag":
        def faithful():
            client, judge_model, anthropic_client, _ = get_judge_client(run.db)
            return rag_scoring.judge_faithfulness(item.context or "", text, client, anthropic_client, judge_model or "")
        asks["faithfulness"] = faithful
    for name, judge in asks.items():
        run.stop_if_asked()
        judged = await asyncio.to_thread(judge)
        add_check(run.db, answer.id, name, "judge", "unchecked", score=judged.score, reason=judged.rationale)
        # "Could not be judged" is an error row, which every average leaves out. It is not a zero.
        run.add_rows(model.id, item.id, {name: judged.score or 0.0},
                     f"{text[:1000]}\n\n--- Judge Rationale ---\n{judged.rationale}", error=judged.score is None)


async def _run_code(run: _Run, model: db_models.Model, item: db_models.GoldenItem, prompt: str, first: Reply,
                    answer: db_models.Answer) -> tuple[Check, str]:
    """The first attempt decides. Returns its check, and the text today's pages show."""
    tests = (json.loads(item.context) if item.context else {}).get("tests")
    if not tests:
        check = Check("unchecked", "This question has no tests to run.")
        _decide(run, answer, check)
        return check, first.text

    checks: list[Check] = []
    texts: list[str] = []
    errors: list[str] = []
    for trial, settings in enumerate(CODE_ATTEMPTS):
        if trial:
            if run.status() in (None, "cancel_requested"):
                break
            reply = await ask(run.db, model.name, prompt, settings)
            if reply.status == "failed":
                errors.append(f"Attempt {trial + 1} generation failed: {reply.error}")
                break
            answer = _save(run, model, item, reply, trial)
        else:
            reply = first
        check = CUT_OFF
        if reply.status == "answered":
            ran = await asyncio.to_thread(code_sandbox.run_code, reply.text, tests)
            result = "right" if ran.passed else "unchecked" if ran.reason == "no_sandbox" else "wrong"
            check = Check(result, "All tests passed." if ran.passed else ran.detail or ran.reason)
        _decide(run, answer, check)
        checks.append(check)
        texts.append(reply.text)

    if checks[0].result == "unchecked":
        return checks[0], first.text
    passed = [c.result == "right" for c in checks]
    shown = passed.index(True) if any(passed) else 0
    summary = _format_code_attempt_summary([(float(p), c.reason) for p, c in zip(passed, checks)], errors, shown)
    # The notes come last, so make room for them.
    text = f"{texts[shown][:1990 - len(summary)]}\n\n{summary}"
    run.add_rows(model.id, item.id, {"pass_at_1": passed[0], "pass_at_3": any(passed)}, text)
    return checks[0], text


async def _answer_item(run: _Run, model: db_models.Model, item: db_models.GoldenItem) -> tuple[Reply, str | None]:
    """Ask one question, and decide and score the answer. Returns the reply and the decision."""
    prompt = build_prompt(run.task_type, item.input, item.context)
    reply = await ask(run.db, model.name, prompt, CODE_ATTEMPTS[0])
    answer = _save(run, model, item, reply)
    run.cache_hits += reply.from_cache
    if reply.refused:
        run.refused[model.name] = reply.refused
    if reply.status == "failed":
        return reply, None

    text, shown, check = reply.text, reply.text, None
    if run.task_type == "code":
        check, shown = await _run_code(run, model, item, prompt, reply, answer)
    elif run.task_type not in NO_RIGHT_OR_WRONG:
        check = CUT_OFF if reply.status == "cut_off" else check_answer(
            run.task_type, text, item.expected_output, item.input, run.labels)
        _decide(run, answer, check)

    scores: dict[str, float] = {}
    if reply.perplexity is not None and "perplexity" in TASK_METRICS[run.task_type]:
        scores["perplexity"] = reply.perplexity
    try:
        scores.update(await asyncio.to_thread(_extra_scores, run.task_type, text, item.expected_output))
    except Exception as exc:
        logger.warning(f"Scores for {model.name} on item {item.id} could not be worked out: {exc}")
    if "f1" in scores and len(item.expected_output.strip(" ().")) == 1:
        del scores["f1"]  # word overlap says nothing about a single letter
        if check and check.result in ("right", "wrong"):
            scores["f1"] = float(check.result == "right")
    for name, score in scores.items():
        add_check(run.db, answer.id, name, "rule", "unchecked", score=score)

    # Unclear is not a zero, so it writes no exact_match row.
    if check and check.result in ("right", "wrong") and "exact_match" in TASK_METRICS[run.task_type]:
        scores["exact_match"] = float(check.result == "right")
    if not shown.strip() and check:
        shown = check.reason  # an empty answer says nothing about why it is wrong
    run.add_rows(model.id, item.id, {**scores, **_speed_scores(reply)}, shown)
    if run.judge:
        await _judge(run, model, item, answer, text)
    return reply, check.result if check else "unchecked"


async def _embed_item(run: _Run, model: db_models.Model, item: db_models.GoldenItem) -> tuple[Reply, str | None]:
    """Right when the right text ranks first."""
    context = json.loads(item.context or "{}")
    candidates, right_one = context.get("candidates", []), context.get("answer_index", 0)
    got = await embed(run.db, model.name, [item.input, *candidates])
    speed = len(got.vectors) / got.seconds if got.seconds else None
    reply = Reply(status="failed" if got.error else "answered", error=got.error, digest=got.digest, total_s=got.seconds,
                  tps=speed, settings_used={"speed_unit": "texts per second"})
    if got.error:
        _save(run, model, item, reply)
        return reply, None

    query, vectors = got.vectors[0], got.vectors[1:]
    ranked, sims = embeddings.rank_by_similarity(query, vectors)
    scores = embeddings.compute_embedding_metrics(query, vectors, right_one)
    top = candidates[ranked[0]] if ranked else None
    reply.text = json.dumps({
        "top_match": top, "top_similarity": sims[ranked[0]] if ranked else None, "ranked_indices": ranked})
    answer = _save(run, model, item, reply)
    if not 0 <= right_one < len(candidates):
        check = Check("unchecked", "This question does not say which text is the right one.")
    elif scores["recall_at_1"]:
        check = Check("right", "The right text ranked first.", top)
    else:
        check = Check("wrong", "Another text ranked first.", top)
    _decide(run, answer, check)
    if check.result != "unchecked":
        run.add_rows(model.id, item.id, scores, reply.text)
    return reply, check.result


async def _run_model(run: _Run, model: db_models.Model, items: list[db_models.GoldenItem]) -> None:
    given_up: str | None = None
    for item in items:
        run.stop_if_asked()
        run.started += 1
        await run.progress("running", f"{model.name} started item {item.id}.", model, item)
        result = None
        try:
            if given_up:
                reply = Reply("failed", error=given_up)
                _save(run, model, item, reply)
            else:
                step = _embed_item if run.task_type == "embedding" else _answer_item
                reply, result = await step(run, model, item)
            error = reply.error if reply.status == "failed" else None
        except Stopped:
            raise
        except Exception as exc:
            logger.exception(f"{model.name} on item {item.id} failed")
            run.db.rollback()
            error = str(exc) or type(exc).__name__

        if error:
            run.failures += 1
            run.messages.append(f"{model.name} / item {item.id}: {error}")
            metrics = dict.fromkeys(_get_metrics_for_run(run.task_type, run.judge), 0.0)
            run.add_rows(model.id, item.id, metrics, error, error=True)
            if not given_up:
                await run.tell("error", error)
                if is_permanent_error(error):
                    given_up = error
                    await run.tell("warning", f"{model.name} was rejected. Its remaining questions were skipped.")
        run.completed += 1
        await run.progress("failed" if error else "running", f"{model.name} finished item {item.id}.", model, item, result)


# ─── Getting ready ───────────────────────────────────────

def _load_models(db: Session, config: dict) -> list[db_models.Model]:
    """Local models first, then cloud ones, which get a row the first time they are used."""
    local = db.query(db_models.Model).filter(db_models.Model.id.in_(config.get("modelIds", []))).order_by(db_models.Model.id).all()
    cloud = []
    for name in config.get("cloudModels", []):
        model = db.query(db_models.Model).filter_by(name=name).first()
        if not model:
            model = db_models.Model(name=name, size_gb=0, family="cloud", params="unknown", quantization="none")
            db.add(model)
            db.commit()
        cloud.append(model)
    if not local and not cloud:
        raise ValueError("No valid models were found for this evaluation run.")
    return local + cloud


def _load_items(db: Session, config: dict, task_type: str) -> list[db_models.GoldenItem]:
    dataset_id = config.get("datasetId")
    if not dataset_id:
        dataset = db.query(db_models.GoldenDataset).filter_by(name=DEFAULT_DATASET_BY_TASK.get(task_type)).first()
        dataset = dataset or db.query(db_models.GoldenDataset).first()
        dataset_id = dataset.id if dataset else None
    items = db.query(db_models.GoldenItem).filter_by(dataset_id=dataset_id).order_by(db_models.GoldenItem.id).all()
    if not items:
        raise ValueError(f"The selected dataset is missing or has no questions for task type '{task_type}'.")
    return items


def _judge_ready(db: Session, task_type: str) -> tuple[bool, str | None]:
    """Whether judges will run, and if not, why."""
    if not _get_llm_metrics_for_task(task_type) and task_type != "rag":
        return False, None
    model = get_judge_model_name(db)
    if not judge_is_enabled(db) or not model:
        return False, "LLM-as-Judge is off or no judge model is selected, so judge metrics will be skipped for this run."
    client, _, anthropic_client, problem = get_judge_client(db)
    if problem:
        return False, problem
    if not client and not anthropic_client:
        return False, f"Judge model '{model}' is not ready, so judge metrics will be skipped for this run."
    return True, None


async def _warm_up(run: _Run) -> None:
    await run.progress("warming_up", "Preparing models, datasets, and scorers.")
    if run.task_type != "summarization":
        return
    if not bertscore.is_available():
        logger.warning("bert_score is not available, so bertscore_f1 will be absent from this run.")
        return
    if bertscore.readiness_state() == "download_required":
        await run.progress("warming_up", "BERTScore is preparing for first use. The first summarization run can take longer.")
        await run.tell("warning", "BERTScore may download a large model on first use (~400MB). This is a one-time download.")


async def run_eval(run_id: int) -> None:
    """Runs in the background with its own database session, outside any request."""
    db: Session = SessionLocal()
    queue = get_or_create_queue(run_id)
    started_at = datetime.now(timezone.utc)
    run: _Run | None = None
    problem: str | None = None
    status = "failed"
    try:
        row = db.query(db_models.EvalRun).filter_by(id=run_id).first()
        if not row:
            return
        if row.status == "cancel_requested":
            row.status = "cancelled"
            db.commit()
            await queue.put({"type": "done", "status": "cancelled", "done": True})
            return

        config = dict(row.config_json or {})
        task_type = str(config.get("taskType", "qa")).lower()
        row.timestamp, row.status = started_at, "running"
        db.commit()
        await queue.put({"type": "status", "status": "running", "done": False})
        try:
            if task_type == "code" and code_sandbox.available() is None:
                raise ValueError("Code questions are switched off: this computer has no sandbox to run model-written code in. "
                                 "They need macOS, or Docker with a Python image.")
            models, items = _load_models(db, config), _load_items(db, config, task_type)
            judge, skipped = _judge_ready(db, task_type)
            run = _Run(db, run_id, queue, task_type, total=len(models) * len(items),
                       labels=sorted({i.expected_output for i in items}), judge=judge, started_at=started_at)
            run.save_config(
                datasetId=items[0].dataset_id, datasetItemCount=len(items), settings=asdict(Settings()), retryCount=0,
                judgeSkipped=bool(skipped), judgeSkipReason=skipped)
            if skipped:
                await run.tell("info", skipped)
            await queue.put({"type": "start", "total": run.total, "done": False})
            generate.forget_models()
            await _warm_up(run)
            for model in models:
                await _run_model(run, model, items)
            status = "completed" if run.completed > run.failures else "failed"
        except Stopped:
            status = "cancelled"
        except Exception as exc:
            logger.exception(f"Run {run_id} failed")
            db.rollback()
            problem = str(exc) or type(exc).__name__

        row = db.query(db_models.EvalRun).filter_by(id=run_id, timestamp=started_at).first()
        if row:
            db.refresh(row)
            failures = run.failures if run else 0
            finished = {
                "durationSeconds": round((datetime.now(timezone.utc) - started_at).total_seconds(), 2),
                "progressPhase": "failed" if problem else "cancelled" if status == "cancelled" else "finished",
                "progressMessage": problem or ("Run stopped." if status == "cancelled" else "Run finished."),
                "errors": ([problem] if problem else []) + (run.messages[:10] if run else []),
            }
            if run:
                finished |= {
                    "completedPairs": run.completed, "startedPairs": run.started, "activePairs": 0,
                    "errorCount": failures, "successfulPairs": run.completed - failures,
                    "completedWithErrors": 0 < failures < run.completed, "refusedSettings": run.refused,
                }
            row.config_json = {**(row.config_json or {}), **finished}
            row.status = status
            db.commit()
        await queue.put({
            "type": "done", "status": status, "errorCount": run.failures if run else 0,
            **({"error": problem} if problem else {}), "done": True})
    finally:
        db.close()
