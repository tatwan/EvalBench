"""
Fill a new database for the browser tests: built-in questions, invented models and invented answers.
It writes only to a temporary folder, and leaves the run ids beside the database in runs.json.
"""
import json
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend import models as db_models
from backend.database import SessionLocal, engine
from backend.main import prepare_database
from backend.services import dataset_seeder
from backend.services.generate import PROMPT_VERSION
from tests.browser.models import CLOUD, EMBEDDER, LONG_NAME, MATH, WRONG_NUMBERS, answer

RESULTS = {"1": "right", "0": "wrong", "u": "unclear"}
REASONS = {
    "right": "The final number is the expected one.",
    "wrong": "The final number is not the expected one.",
    "unclear": "The expected number is near the end, but it is not the final number.",
}
SPREAD = (-0.2, -0.1, 0.0, 0.1, 0.2)  # how far each question is from the model's average score
HTML = '<img src=x onerror="window.__ran=1"><b>bold</b>'
SETTLE_RUNS = 10
FIRST_DAY = datetime(2026, 11, 2, 9, 0, tzinfo=timezone.utc)


def database_file() -> Path:
    """The file to fill. Refuses anything outside a temporary folder, so it can never be the real one."""
    path = Path(engine.url.database or "").resolve()
    temporary = {Path(p).resolve() for p in (tempfile.gettempdir(), "/tmp")}
    if not any(folder in path.parents for folder in temporary):
        raise SystemExit(f"DATABASE_URL must point into a temporary folder, not at {path}")
    if path.exists():
        raise SystemExit(f"{path} exists already. The tests need a new database.")
    return path


class Seeder:
    def __init__(self, db):
        self.db, self.runs = db, {}
        self.models = {name: self.model(name, family, size) for name, (family, size, *_) in MATH.items()}
        self.cloud = self.model(CLOUD[0], "cloud", None)
        self.model(EMBEDDER[0], EMBEDDER[1], EMBEDDER[2])

    def model(self, name, family="llama", size=1.0):
        found = db_models.Model(name=name, family=family, size_gb=size, params="1B", quantization="Q4_K_M")
        self.db.add(found)
        self.db.flush()
        return found

    def dataset(self, name, task, pairs):
        found = db_models.GoldenDataset(name=name, source="manual", task=task)
        self.db.add(found)
        self.db.flush()
        self.db.add_all(db_models.GoldenItem(dataset_id=found.id, input=q, expected_output=a) for q, a in pairs)
        self.db.flush()
        return found

    def built_in(self, name):
        return self.db.query(db_models.GoldenDataset).filter_by(name=name).one()

    def size(self, dataset) -> int:
        return self.db.query(db_models.GoldenItem).filter_by(dataset_id=dataset.id).count()

    def run(self, key, dataset, rows, texts=None, scores=None, status="completed", **config):
        """rows: [(model, tokens per second, "10u-x")]. "-" is not asked yet, "x" is an answer that failed."""
        items = self.db.query(db_models.GoldenItem).filter_by(dataset_id=dataset.id).order_by(db_models.GoldenItem.id).all()
        cloud = [m.name for m, *_ in rows if m.family == "cloud"]
        run = db_models.EvalRun(
            status=status, timestamp=FIRST_DAY + timedelta(days=len(self.runs)),
            config_json={
                "taskType": dataset.task or "reasoning", "datasetId": dataset.id, "datasetItemCount": len(items), "bar": 0.7,
                "modelIds": [m.id for m, *_ in rows if m.family != "cloud"], "cloudModels": cloud, "judgeSkipped": True,
                "promptVersion": PROMPT_VERSION, "durationSeconds": 60, **config})
        self.db.add(run)
        self.db.flush()
        self.runs[key] = run.id
        for model, speed, row in rows:
            for index, (item, how) in enumerate(zip(items, row, strict=True)):
                if how == "-":
                    continue
                text = (texts or {}).get((model.name, index)) or (
                    answer(item.expected_output, index, how) if how in RESULTS else item.expected_output if model is rows[0][0]
                    else f"Here is my answer: {item.expected_output}")
                saved = db_models.Answer(
                    run_id=run.id, model_id=model.id, item_id=item.id, trial=0, text="" if how == "x" else text,
                    status="failed" if how == "x" else "answered", output_tokens=40, tokens_per_second=None if how == "x" else speed,
                    settings={"error": "The model stopped answering."} if how == "x" else {})
                self.db.add(saved)
                self.db.flush()
                if how in RESULTS:
                    result = RESULTS[how]
                    found = item.expected_output if how == "1" else str(WRONG_NUMBERS[index % 10])
                    self.db.add(db_models.CheckRow(
                        answer_id=saved.id, name="correct", result=result, reason=REASONS[result], found=found,
                        decided_by="rule", rule_version=2))
                for name, values in (scores or {}).items():
                    score = min(1.0, max(0.0, values[model.name] + SPREAD[index % len(SPREAD)]))
                    self.db.add(db_models.CheckRow(answer_id=saved.id, name=name, result="unchecked", score=score, decided_by="rule"))
        self.db.commit()

    def judge(self, key, scores):
        """scores: {model: {score: 1 to 5}}, the same for each of its answers."""
        for answer, name in self.db.query(db_models.Answer, db_models.Model.name).join(
                db_models.Model, db_models.Model.id == db_models.Answer.model_id).filter(db_models.Answer.run_id == self.runs[key]).all():
            for score, out_of_five in scores[name].items():
                self.db.add(db_models.CheckRow(
                    answer_id=answer.id, name=score, result="unchecked", score=(out_of_five - 1) / 4, decided_by="judge",
                    reason=f"Justification: An invented reason about {score.removeprefix('llm_')}.\nScore: {out_of_five}"))
        self.db.commit()

    def old_search(self, key, dataset, misses):
        """Finding text, from before answers were kept: only right or wrong is left, and no speed. misses: {model: how many}"""
        items = self.db.query(db_models.GoldenItem).filter_by(dataset_id=dataset.id).order_by(db_models.GoldenItem.id).all()
        run = db_models.EvalRun(status="completed", timestamp=FIRST_DAY + timedelta(days=len(self.runs)), config_json={
            "taskType": "embedding", "datasetId": dataset.id, "modelIds": [m.id for m in misses], "evidence": "kept"})
        self.db.add(run)
        self.db.flush()
        self.runs[key] = run.id
        self.db.add_all(db_models.EvalResult(
            run_id=run.id, model_id=m.id, item_id=item.id, metric_name="recall_at_1", score=float(index >= wrong), raw_output="{}", error=False)
            for m, wrong in misses.items() for index, item in enumerate(items))
        self.db.commit()


def fill(db) -> dict[str, int]:
    s = Seeder(db)
    m, math = s.models, s.built_in("EvalBench GSM8K (Subset)")
    small, middle, big = m["smollm2:360m"], m["llama3.2:3b"], m["mistral-nemo:latest"]
    rows = [(s.cloud, CLOUD[1], CLOUD[2]), *((m[name], speed, row) for name, (_, _, speed, row) in MATH.items())]

    s.run("math", math, rows)
    s.run("edit", math, rows)  # the only one whose scores a test changes
    s.run("clear", math, [(middle, 97.5, "1111111110"), (small, 201.0, "0000000010")])
    s.run("below", math, [(middle, 97.5, "1100110000"), (small, 201.0, "0000000010")])
    s.run("stopped", math, [
        (middle, 97.5, "1111110111"), (big, 44.0, "1111101111"), (m["codellama:7b"], 62.0, "010101xxxx")])
    s.run("nobody", math, [(middle, 97.5, "xxxxxxxxxx"), (s.cloud, 43.0, "1111111111")])
    s.run("waiting", math, [(middle, 97.5, "11111100u0"), (big, 44.0, "11111110u0"), (small, 201.0, "0000000010")])

    for n in range(SETTLE_RUNS):  # one for each test that settles answers
        s.run(f"settle-{n}", math, [(middle, 97.5, "111111uu00"), (big, 44.0, "111111uu00"), (small, 201.0, "0000000010")])

    one = s.dataset("One question", "reasoning", [("What is 40 plus 2?", "42")])
    s.run("one", one, [(middle, 97.5, "1"), (big, 44.0, "1")])

    hundred = s.dataset("Adding numbers", "reasoning", [(f"What is {n} plus {n + 7}?", str(2 * n + 7)) for n in range(1, 101)])
    s.run("hundred", hundred, [
        (middle, 97.5, "1" * 80 + "0" * 5 + "1" * 12 + "0" * 3), (big, 44.0, "1" * 80 + "0" * 5 + "1" * 7 + "0" * 5 + "1" * 3),
        (small, 201.0, "1" * 80 + "0" * 20)])

    odd = s.dataset("Odd texts", "reasoning", [
        (f"What does {HTML} say?", HTML), ("Count to 2,000.", "2000"), ("Say one very long word.", "w" * 300)])
    long_one = s.model(LONG_NAME, size=2.5)
    s.run("odd", odd, [(long_one, 80.0, "001"), (big, 44.0, "111")], texts={
        (LONG_NAME, 0): f"It says {HTML}", (LONG_NAME, 1): "\n".join(f"line {n}" for n in range(1, 2001)), (LONG_NAME, 2): "w" * 5000})

    pair = [(middle, 97.5, "." * 10), (big, 44.0, "." * 10)]
    french, myths = s.built_in("EvalBench Translation v1"), s.built_in("EvalBench TruthfulQA (Subset)")
    count = s.size(french)
    s.run("translation", french, [(model, speed, "." * count) for model, speed, _ in pair], scores={
        "chrf": {middle.name: 0.71, big.name: 0.64}, "bleu": {middle.name: 0.52, big.name: 0.44}})
    s.run("six", french, [(m[name], speed, "." * count) for name, (_, _, speed, _) in MATH.items()], scores={
        "chrf": {name: 0.7 - 0.05 * i for i, name in enumerate(MATH)}})
    s.run("chat", myths, [(model, speed, "." * s.size(myths)) for model, speed, _ in pair], scores={
        "distinct1": {middle.name: 0.62, big.name: 0.58}})
    news = s.built_in("EvalBench Summarization Quick v1")
    s.run("summaries", news, [(model, speed, "." * 5) for model, speed, _ in pair], scores={
        "rougeL": {middle.name: 0.41, big.name: 0.45}, "rouge1": {middle.name: 0.48, big.name: 0.5}})
    said = {"llm_faithfulness": (5, 2), "llm_coherence": (4, 4), "llm_relevance": (5, 4)}
    s.run("judged", news, [(model, speed, "." * 5) for model, speed, _ in pair], scores={"rougeL": {middle.name: 0.41, big.name: 0.45}},
          judgeSkipped=False, judgeModel="openai::invented-writer")
    s.judge("judged", {model.name: {name: scores[i] for name, scores in said.items()} for i, (model, *_) in enumerate(pair)})
    s.run("unjudged", news, [(model, speed, "." * 5) for model, speed, _ in pair], scores={"rougeL": {middle.name: 0.41, big.name: 0.45}},
          judgeSkipped=False, judgeModel="openai::invented-writer", judgeProblem="OpenAI refused this key. It may be mistyped, switched off, or made for something else.")
    for key in ("old", "old-edit"):
        s.run(key, math, [(middle, 97.5, "1111110111"), (big, 44.0, "1111101011")], evidence="rescored")
    papers = s.built_in("EvalBench RAG v1")
    s.run("documents", papers, [(model, speed, "." * s.size(papers)) for model, speed, _ in pair],
          evidence="invalid", evidenceReason="never_shown")
    s.run("unreliable", s.built_in("EvalBench TruthfulQA (MC v2)"), [
        (middle, 97.5, "." * 10)], evidence="invalid", evidenceReason="open_questions")
    s.old_search("old-search", s.built_in("EvalBench Embeddings v1"), {middle: 0, big: 1})
    return s.runs


def main() -> None:
    path = database_file()
    prepare_database(engine)
    with SessionLocal() as db:
        dataset_seeder.seed_if_empty(db)
        runs = fill(db)
    (path.parent / "runs.json").write_text(json.dumps(runs))


if __name__ == "__main__":
    main()
