"""
Eval runner: executes one EvalRun in the background.

One model at a time and one question at a time, so that speeds are fair. For each:
  1. ask the model (generate.ask, the same rules for local and cloud)
  2. save the answer in full
  3. decide right, wrong or unclear by rule
  4. add scores that decide nothing: word overlap, toxicity, judges
Old runs keep their scores in eval_results. Nothing is written there any more.
"""
import asyncio
import json
import logging
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Callable

from sqlalchemy.orm import Session

from backend import models as db_models
from backend.database import SessionLocal
from backend.scoring import (
    llm_judge, bertscore, bleu, code_sandbox, distinct, embeddings, exact_match, meteor, rag as rag_scoring, rouge, semantic_sim, toxicity,
)
from backend.scoring.answer_check import Check, check_answer
from backend.scoring.llm_judge import JudgeScore, evaluate_with_llm, get_judge_model_name, judge_is_enabled
from backend.services import generate, progress, providers
from backend.services.answers import CORRECT, add_check, missing_pairs, save_answer
from backend.services.generate import Reply, Settings, ask, build_prompt, embed, is_permanent_error

logger = logging.getLogger(__name__)

# The first attempt decides. The other two are for pass@3, so they are allowed to vary.
CODE_ATTEMPTS = (Settings(), Settings(temperature=0.85, seed=2), Settings(temperature=1.0, seed=3))

NO_RIGHT_OR_WRONG = {"summarization", "chat", "translation"}
JUDGE_OFF = "LLM-as-Judge is off or no judge model is selected, so judge metrics will be skipped for this run."  # kept with runs, never shown
NO_SANDBOX = ("Code questions are switched off: this computer has no sandbox to run model-written code in. "
              "They need macOS, or Docker with a Python image.")
CUT_OFF = Check("wrong", "It ran out of room before it finished answering.")


# ─── Which scores each task gets ────────────────────────
# Beside right and wrong, which answer_check decides, and speed, which is kept with the answer.

TASK_METRICS: dict[str, list[str]] = {
    "summarization": ["rouge1", "rouge2", "rougeL", "rougeLsum", "bertscore_f1", "meteor", "semantic_sim", "llm_coherence", "llm_relevance", "llm_faithfulness", "perplexity"],
    "qa":            ["f1", "semantic_sim", "llm_relevance", "llm_correctness", "llm_faithfulness", "perplexity"],
    "chat":          ["distinct1", "distinct2", "semantic_sim", "llm_fluency", "llm_coherence", "perplexity"],
    "translation":   ["bleu", "chrf", "meteor", "semantic_sim"],
    "code":          ["rouge1", "distinct1", "pass_at_3"],
    "reasoning":     ["f1", "llm_correctness"],
    "knowledge":     ["f1", "llm_relevance", "llm_correctness", "perplexity"],
    "embedding":     ["recall_at_3", "mrr"],
    "classification":[],
    "safety":        ["toxicity", "llm_relevance"],
    "rag":           ["f1", "faithfulness"],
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


def judge_scores_for(task_type: str) -> list[str]:
    """What a judge is asked about each answer. In document questions one of them has an older name."""
    return [m for m in TASK_METRICS.get(task_type.lower(), []) if m.startswith("llm_") or m == "faithfulness"]


def judge_asks(db: Session, task_type: str, item: db_models.GoldenItem, text: str, ref: str | None) -> dict[str, Callable[[], JudgeScore]]:
    """
    The judge's questions about one answer, by the name of the score. `ref` is the judge this run began with:
    choosing another in Settings must not send these answers to someone else.
    """
    # A summary is judged against its article, which is the question itself.
    source = item.input if task_type == "summarization" else item.context or item.input

    def faithful() -> JudgeScore:
        client, judge_model, anthropic_client, missing = llm_judge.get_model_client(db, ref)
        return rag_scoring.judge_faithfulness(item.context or "", text, client, anthropic_client, judge_model or "", missing)
    return {name: faithful if name == "faithfulness" else (lambda name=name: evaluate_with_llm(
        db, name, item.input, text, context_text=source, expected_text=item.expected_output, judge=ref)) for name in judge_scores_for(task_type)}


class JudgeWatch:
    """Sees every reply of a judge, and says when asking further is of no use."""
    PATIENCE = 3  # failures in a row that might pass, such as a lost connection

    def __init__(self, db: Session, ref: str | None):
        self.db, self.ref, self.provider = db, ref, providers.split(ref or "")[0]
        self.key = providers.key_of(db, self.provider)
        self.in_a_row, self.gave_up, self.worked = 0, False, False

    def saw(self, judged: JudgeScore) -> str | None:
        """Why it failed, in plain words, or None when it did not."""
        if not judged.problem:
            self.in_a_row = 0
            if judged.score is not None and not self.worked:
                self.worked = True
                providers.remember(self.db, self.provider, None, self.key)
            return None
        self.in_a_row += 1
        self.gave_up = judged.problem.permanent or self.in_a_row >= self.PATIENCE
        providers.remember(self.db, self.provider, judged.problem, self.key)
        return judged.problem.message


# ─── One run ─────────────────────────────────────────────

class Stopped(Exception):
    """The run was cancelled, or wiped, while it was going."""


@dataclass
class _Run:
    """What the loop needs to know, and the counts it keeps."""
    db: Session
    id: int
    task_type: str
    total: int
    labels: list[str]
    judge: JudgeWatch | None  # None: nobody is asked
    started_at: datetime  # when the run began, also after a retry: with the id, it says which run this is
    settings: Settings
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
        progress.publish(self.id, {"type": kind, "message": message, "done": False})

    async def progress(
        self, phase: str, message: str, model: db_models.Model | None = None,
        item: db_models.GoldenItem | None = None, check: Check | None = None, tps: float | None = None,
    ) -> None:
        active = self.started - self.completed
        name = providers.shown(model.name) if model else None
        self.save_config(
            totalPairs=self.total, completedPairs=self.completed, startedPairs=self.started, activePairs=active,
            errorCount=self.failures, cacheHits=self.cache_hits, progressPhase=phase, progressMessage=message,
            **({"currentModel": name} if name else {}),
        )
        progress.publish(self.id, {
            "type": "progress", "completed": self.completed, "started": self.started, "active": active,
            "total": self.total, "percent": round(self.completed / self.total * 100) if self.total else 100,
            "model": name, "phase": phase, "message": message, "done": False,
            "modelId": model.id if model else None, "itemId": item.id if item else None,
            "result": check.result if check else None, "found": check.found if check else None, "tps": tps,
        })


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


async def _judge(run: _Run, item: db_models.GoldenItem, answer: db_models.Answer, text: str) -> None:
    """Scores shown beside the result. A judge never decides right or wrong."""
    for name, judge in judge_asks(run.db, run.task_type, item, text, run.judge.ref).items():
        run.stop_if_asked()
        judged = await asyncio.to_thread(judge)
        # No score means it could not be judged. Every average leaves it out; it is not a zero.
        add_check(run.db, answer.id, name, "judge", "unchecked", score=judged.score, reason=judged.rationale)
        if problem := run.judge.saw(judged):
            run.save_config(judgeProblem=problem)
        if run.judge.gave_up:
            run.judge = None  # the answers go on; they can be judged later
            return


async def _run_code(run: _Run, model: db_models.Model, item: db_models.GoldenItem, prompt: str, first: Reply,
                    answer: db_models.Answer) -> Check:
    """The first attempt decides. The others only say whether the model can do it at all."""
    tests = (json.loads(item.context) if item.context else {}).get("tests")
    if not tests:
        check = Check("unchecked", "This question has no tests to run.")
        _decide(run, answer, check)
        return check

    first_id = answer.id
    checks: list[Check] = []
    for trial, settings in enumerate(CODE_ATTEMPTS):
        if trial:
            if run.status() in (None, "cancel_requested"):
                break
            reply = await ask(run.db, providers.ref_of(model.name, model.family), prompt, settings)
            if reply.status == "failed":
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

    if checks[0].result != "unchecked":
        passed = any(c.result == "right" for c in checks)
        add_check(run.db, first_id, "pass_at_3", "rule", "unchecked", score=float(passed))
    return checks[0]


async def _answer_item(run: _Run, model: db_models.Model, item: db_models.GoldenItem) -> tuple[Reply, Check | None]:
    """Ask one question, and decide and score the answer. Returns the reply and the decision."""
    prompt = build_prompt(run.task_type, item.input, item.context)
    reply = await ask(run.db, providers.ref_of(model.name, model.family), prompt, run.settings)
    answer = _save(run, model, item, reply)
    run.cache_hits += reply.from_cache
    if reply.refused:
        run.refused[model.name] = reply.refused
    if reply.status == "failed":
        return reply, None

    text, check = reply.text, None
    if run.task_type == "code":
        check = await _run_code(run, model, item, prompt, reply, answer)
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
        logger.warning(f"Scores for {providers.shown(model.name)} on item {item.id} could not be worked out: {exc}")
    if "f1" in scores and len(item.expected_output.strip(" ().")) == 1:
        del scores["f1"]  # word overlap says nothing about a single letter
        if check and check.result in ("right", "wrong"):
            scores["f1"] = float(check.result == "right")
    for name, score in scores.items():
        add_check(run.db, answer.id, name, "rule", "unchecked", score=score)
    if run.judge:
        await _judge(run, item, answer, text)
    return reply, check or Check("unchecked", "This task has no right or wrong.")


async def _embed_item(run: _Run, model: db_models.Model, item: db_models.GoldenItem) -> tuple[Reply, Check | None]:
    """Right when the right text ranks first."""
    context = json.loads(item.context or "{}")
    candidates, right_one = context.get("candidates", []), context.get("answer_index", 0)
    got = await embed(run.db, providers.ref_of(model.name, model.family), [item.input, *candidates])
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
        for name in ("recall_at_3", "mrr"):
            add_check(run.db, answer.id, name, "rule", "unchecked", score=scores[name])
    return reply, check


async def _run_model(run: _Run, model: db_models.Model, items: list[db_models.GoldenItem]) -> None:
    given_up: str | None = None
    for item in items:
        run.stop_if_asked()
        run.started += 1
        await run.progress("running", f"{providers.shown(model.name)} started item {item.id}.", model, item)
        check = speed = None
        try:
            if given_up:
                reply = Reply("failed", error=given_up)
                _save(run, model, item, reply)
            else:
                step = _embed_item if run.task_type == "embedding" else _answer_item
                reply, check = await step(run, model, item)
            error, speed = reply.error if reply.status == "failed" else None, reply.tps
        except Stopped:
            raise
        except Exception as exc:
            logger.exception(f"{providers.shown(model.name)} on item {item.id} failed")
            run.db.rollback()
            error = str(exc) or type(exc).__name__

        if error:
            run.failures += 1
            run.messages.append(f"{providers.shown(model.name)} / item {item.id}: {error}")
            if not given_up:
                await run.tell("error", error)
                if is_permanent_error(error):
                    given_up = error
                    await run.tell("warning", f"{providers.shown(model.name)} was rejected. Its remaining questions were skipped.")
        run.completed += 1
        await run.progress("failed" if error else "running", f"{providers.shown(model.name)} finished item {item.id}.", model, item, check, speed)


# ─── Getting ready ───────────────────────────────────────

def _load_models(db: Session, config: dict) -> list[db_models.Model]:
    """Local models first, then cloud ones, which get a row the first time they are used."""
    local = db.query(db_models.Model).filter(db_models.Model.id.in_(config.get("modelIds", []))).order_by(db_models.Model.id).all()
    known = {providers.ref_of(m.name, m.family): m for m in db.query(db_models.Model).filter_by(family="cloud")}
    cloud = []
    for name in config.get("cloudModels", []):
        ref = providers.from_before(name)
        if ref not in known:
            known[ref] = db_models.Model(name=ref, size_gb=0, family="cloud", params="unknown", quantization="none")
            db.add(known[ref])
            db.commit()
        cloud.append(known[ref])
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


def is_judged(task_type: str) -> bool:
    return bool(judge_scores_for(task_type))


def _judge_ready(db: Session, task_type: str, wanted: bool = True, ref: str | None = None) -> tuple[bool, str | None]:
    """Whether judges will run, and if not, why. `wanted` is what was chosen for this run, and `ref` the judge."""
    if not is_judged(task_type):
        return False, None
    model = ref or get_judge_model_name(db)
    if not wanted or not judge_is_enabled(db) or not model:
        return False, JUDGE_OFF
    client, _, anthropic_client, problem = llm_judge.get_model_client(db, model)
    if problem:
        return False, f"The judge, {providers.shown(model)}, could not be asked. {problem}"
    if not client and not anthropic_client:
        return False, f"The judge, {providers.shown(model)}, is not set up in Settings."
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


def _clear(db: Session, run_id: int, pairs: set[tuple[int, int]]) -> None:
    """Remove what a failed or unfinished answer left behind, so that it can be asked again."""
    answer = db_models.Answer
    ids = [id_ for id_, *pair in db.query(answer.id, answer.model_id, answer.item_id).filter_by(run_id=run_id) if tuple(pair) in pairs]
    db.query(db_models.CheckRow).filter(db_models.CheckRow.answer_id.in_(ids)).delete()
    db.query(answer).filter(answer.id.in_(ids)).delete()
    db.commit()


async def run_eval(run_id: int, only_missing: bool = False) -> None:
    """
    Runs in the background with its own database session, outside any request.
    `only_missing` tries a run again: answers it has are kept, and the rest are asked under the settings it began with.
    """
    db: Session = SessionLocal()
    began = datetime.now(timezone.utc)
    started_at = began
    seconds_before = 0.0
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
            progress.publish(run_id, {"type": "done", "status": "cancelled", "done": True})
            return

        config = dict(row.config_json or {})
        task_type = str(config.get("taskType", "qa")).lower()
        if only_missing:
            started_at, seconds_before = row.timestamp, config.get("durationSeconds") or 0.0
        row.timestamp, row.status = started_at, "running"
        row.config_json = {**config, "promptVersion": generate.PROMPT_VERSION}
        db.commit()
        progress.publish(run_id, {"type": "status", "status": "running", "done": False})
        try:
            if task_type == "code" and code_sandbox.available() is None:
                raise ValueError(NO_SANDBOX)
            models, items = _load_models(db, config), _load_items(db, config, task_type)
            todo = {(model.id, item.id) for model in models for item in items}
            settings = Settings(**config["settings"]) if only_missing and config.get("settings") else Settings()
            # The judge that was tried when the run was started, even if Settings names another by now.
            ref = providers.from_before(config["judgeModel"]) if config.get("judgeModel") else get_judge_model_name(db)
            judge, skipped = _judge_ready(db, task_type, config.get("useJudge", True), ref)
            if only_missing:
                todo &= missing_pairs(db, row, todo)
                _clear(db, run_id, todo)
                # Scores from two judges, or from some answers only, would not compare.
                before = config.get("judgeModel")
                if config.get("judgeSkipped") or config.get("judgeProblem") or (before and providers.from_before(before)) != get_judge_model_name(db):
                    judge, skipped = False, config.get("judgeSkipReason")
            judged_by = {"judgeModel": ref, "judgeProvider": providers.split(ref)[0]} if judge else {}
            run = _Run(db, run_id, task_type, total=len(models) * len(items),
                       labels=sorted({i.expected_output for i in items}), judge=JudgeWatch(db, ref) if judge else None, started_at=started_at,
                       settings=settings, refused=dict(config.get("refusedSettings") or {}) if only_missing else {})
            run.completed = run.started = run.total - len(todo)
            run.save_config(
                datasetId=items[0].dataset_id, datasetItemCount=len(items), settings=asdict(settings), retryCount=0,
                judgeSkipped=bool(skipped), judgeSkipReason=skipped, **judged_by)
            if skipped:
                await run.tell("info", skipped)
            progress.publish(run_id, {"type": "start", "total": run.total, "done": False})
            generate.forget_models()
            await _warm_up(run)
            for model in models:
                await _run_model(run, model, [i for i in items if (model.id, i.id) in todo])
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
                "durationSeconds": round(seconds_before + (datetime.now(timezone.utc) - began).total_seconds(), 2),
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
        progress.publish(run_id, {
            "type": "done", "status": status, "errorCount": run.failures if run else 0,
            **({"error": problem} if problem else {}), "done": True})
    finally:
        db.close()
