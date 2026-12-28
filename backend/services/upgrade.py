"""
Bring an older database along, once.

Version 2: old scores were often wrong, so runs whose answers were kept are scored
again and the rest are labelled. Version 3: datasets record their task, and summary
runs that never asked for a summary are labelled.

Nothing is deleted: the old database is copied first, every change happens in one
transaction, and old values stay in the reason or the row.

Plain SQL on purpose. It works on tables as they were, not as the models are now.
"""
import hashlib
import json
import logging
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateIndex, CreateTable

from backend.models import Answer, CheckRow
from backend.scoring.answer_check import RULE_VERSION, Check, check_answer
from backend.scoring.code_sandbox import run_code
from backend.services.task_info import task_of

logger = logging.getLogger(__name__)

VERSION = 3
CUT_AT = 2000  # characters the old table kept of each answer

RESCORED = {"reasoning", "code", "knowledge", "classification", "qa"}
_JUDGE_NOTES = "\n\n--- Judge Rationale ---"
_CODE_NOTES = "\n\n# EvalBench code attempts:"
_OTHER_ATTEMPT = "# Displayed code is from attempt"
_LETTER = re.compile(r"\(?[A-Ea-e][).]?")


class UpgradeStopped(RuntimeError):
    """The upgrade could not be done, and the database is as it was."""


@dataclass
class UpgradeReport:
    backup_path: Path | None = None
    runs_before: int = 0
    runs_after: int = 0
    rescored: list[int] = field(default_factory=list)
    kept: list[int] = field(default_factory=list)
    invalid: list[int] = field(default_factory=list)


def _count(db: sqlite3.Connection, table: str) -> int:
    """How many rows, or 0 if there is no such table yet."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone():
        return 0
    return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def _count_runs(db: sqlite3.Connection) -> int:
    return _count(db, "eval_runs")


def _back_up(db: sqlite3.Connection, database: Path) -> Path:
    path = database.with_name(f"evalbench.backup-{datetime.now():%Y%m%d-%H%M%S}.db")
    if path.exists():
        raise FileExistsError(f"{path.name} is already there")
    copy = sqlite3.connect(path)
    try:
        db.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or _count_runs(copy) != _count_runs(db):
            raise OSError("the copy does not match the original")
    finally:
        copy.close()
    return path


def upgrade(database_path: Path) -> UpgradeReport:
    """Safe to call at every start. Raises UpgradeStopped, with nothing changed, if it cannot finish."""
    if not database_path.exists():
        return UpgradeReport()
    db = sqlite3.connect(database_path, isolation_level=None, timeout=10)  # transactions are ours to manage
    db.row_factory = sqlite3.Row
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if version >= VERSION:
            return UpgradeReport()
        report = UpgradeReport(runs_before=_count_runs(db))
        try:
            if report.runs_before or _count(db, "golden_datasets"):
                report.backup_path = _back_up(db, database_path)
            db.execute("BEGIN IMMEDIATE")
            if report.runs_before and version < 2:
                _add_tables(db)
                _bring_runs_along(db)
            _add_dataset_tasks(db)
            if report.runs_before:
                _mark_summaries(db)
                _sum_up(db, report)
                report.runs_after = _count_runs(db)
                if report.runs_after != report.runs_before:
                    raise RuntimeError("the number of runs changed")
            db.execute(f"PRAGMA user_version = {VERSION}")
            db.execute("COMMIT")
        except Exception as error:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise UpgradeStopped(
                f"Your past runs could not be upgraded, so EvalBench stopped and changed nothing. Reason: {error}") from error
    finally:
        db.close()
    logger.info("Past runs upgraded: %s", report)
    return report


def mark_as_new(database_path: Path) -> None:
    """For a database this version has just made. It has no old runs, now or later."""
    db = sqlite3.connect(database_path)
    try:
        db.execute(f"PRAGMA user_version = {VERSION}")
    finally:
        db.close()


def _add_tables(db: sqlite3.Connection) -> None:
    dialect = sqlite.dialect()
    for table in (Answer.__table__, CheckRow.__table__):
        db.execute(str(CreateTable(table, if_not_exists=True).compile(dialect=dialect)))
        for index in table.indexes:
            db.execute(str(CreateIndex(index, if_not_exists=True).compile(dialect=dialect)))
    # The first releases had no saved answers.
    db.execute("CREATE TABLE IF NOT EXISTS response_cache (key VARCHAR(64) PRIMARY KEY, response TEXT NOT NULL, "
               "eval_count INTEGER, eval_duration INTEGER, created_at VARCHAR)")
    if "error" not in {column["name"] for column in db.execute("PRAGMA table_info(eval_results)")}:
        db.execute("ALTER TABLE eval_results ADD COLUMN error BOOLEAN DEFAULT 0")


# ── Runs ──────────────────────────────────────────────────

def _config(run: sqlite3.Row) -> dict:
    return json.loads(run["config_json"] or "{}") or {}


def _save_config(db: sqlite3.Connection, run: sqlite3.Row, config: dict) -> None:
    db.execute("UPDATE eval_runs SET config_json = ? WHERE id = ?", (json.dumps(config), run["id"]))


def _sum_up(db: sqlite3.Connection, report: UpgradeReport) -> None:
    lists = {"rescored": report.rescored, "kept": report.kept, "invalid": report.invalid}
    for run in db.execute("SELECT id, config_json FROM eval_runs ORDER BY id"):
        if evidence := _config(run).get("evidence"):
            lists[evidence].append(run["id"])


def _add_dataset_tasks(db: sqlite3.Connection) -> None:
    columns = {column["name"] for column in db.execute("PRAGMA table_info(golden_datasets)")}
    if not columns:
        return  # no such table yet; it will be made with the column
    if "task" not in columns:
        db.execute("ALTER TABLE golden_datasets ADD COLUMN task VARCHAR")
    for dataset in db.execute("SELECT id, name, source FROM golden_datasets WHERE task IS NULL").fetchall():
        if task := task_of(dataset["name"], dataset["source"]):
            db.execute("UPDATE golden_datasets SET task = ? WHERE id = ?", (task, dataset["id"]))


def _mark_summaries(db: sqlite3.Connection) -> None:
    """Until version 3 the model got the article and no request, so what it wrote need not be a summary."""
    for run in db.execute("SELECT id, config_json FROM eval_runs ORDER BY id").fetchall():
        config = _config(run)
        if str(config.get("taskType")).lower() == "summarization" and not config.get("promptVersion"):
            _save_config(db, run, {**config, "evidence": "invalid", "evidenceReason": "never_asked"})


def _bring_runs_along(db: sqlite3.Connection) -> None:
    for run in db.execute("SELECT * FROM eval_runs ORDER BY id").fetchall():
        if db.execute("SELECT 1 FROM answers WHERE run_id = ?", (run["id"],)).fetchone():
            continue  # already made under the new rules
        config = _config(run)
        task = str(config.get("taskType", "qa")).lower()
        results = db.execute(
            "SELECT r.*, i.input, i.expected_output, i.context, m.name AS model FROM eval_results r "
            "JOIN golden_items i ON i.id = r.item_id JOIN models m ON m.id = r.model_id "
            "WHERE r.run_id = ? ORDER BY r.id", (run["id"],)).fetchall()

        letters = bool(results) and all(_LETTER.fullmatch(r["expected_output"].strip()) for r in results)
        reason = None
        if not results and task in RESCORED:
            evidence, bad_metrics, reason = "invalid", set(), "no_answers"
        elif task in RESCORED or (task == "safety" and letters):
            evidence = "rescored"
            _score_again(db, run, task, results)
            # This judge was given an empty space where the expected answer belongs.
            bad_metrics = {"llm_correctness"}
        elif task in ("rag", "safety"):
            # The models never saw the documents; open questions cannot be matched word for word.
            evidence, bad_metrics = "invalid", set()
            reason = "never_shown" if task == "rag" else "open_questions"
        else:
            evidence = "kept"
            # The faithfulness judge never saw the article.
            bad_metrics = {r["metric_name"] for r in results if r["metric_name"].startswith("llm_")} if task == "summarization" else set()

        config["evidence"] = evidence
        if reason:
            config["evidenceReason"] = reason
        bad_metrics &= {r["metric_name"] for r in results}
        if bad_metrics:
            _mark_metrics_invalid(db, run["id"], bad_metrics)
            config["invalidMetrics"] = sorted(bad_metrics)
        _save_config(db, run, config)


def _mark_metrics_invalid(db: sqlite3.Connection, run_id: int, metrics: set[str]) -> None:
    """Rows marked as errors are left out of every average. Their values stay."""
    for metric in metrics:
        db.execute("UPDATE eval_results SET error = 1 WHERE run_id = ? AND metric_name = ?", (run_id, metric))


# ── Answers ───────────────────────────────────────────────

def _saved_text(db: sqlite3.Connection, model: str, question: str, attempt: int = 0) -> str | None:
    key = f"{model}:{question}" + (f":attempt:{attempt}" if attempt else "")
    row = db.execute("SELECT response FROM response_cache WHERE key = ?", (hashlib.sha256(key.encode()).hexdigest(),)).fetchone()
    if not row:
        return None
    try:
        saved = json.loads(row["response"])
    except ValueError:
        return row["response"]
    return saved.get("response") if isinstance(saved, dict) and "response" in saved else row["response"]


def _full_text(db: sqlite3.Connection, row: sqlite3.Row) -> str | None:
    """The answer in full, or None if part of it is lost."""
    raw = row["raw_output"] or ""
    kept = raw.split(_CODE_NOTES)[0].split(_JUDGE_NOTES)[0]
    saved = _saved_text(db, row["model"], row["input"])
    if _OTHER_ATTEMPT in raw:
        return saved  # the row shows a later attempt, and the first one decides
    # A saved answer only counts if it is the one this run got.
    if saved is not None and saved.startswith(kept):
        return saved
    was_cut = len(raw) >= CUT_AT or (_JUDGE_NOTES in raw and len(kept) >= 1500)
    return None if was_cut else kept


def _score_again(db: sqlite3.Connection, run: sqlite3.Row, task: str, results: list[sqlite3.Row]) -> None:
    labels = sorted({r["expected_output"] for r in results})
    pairs: dict[tuple[int, int], dict[str, sqlite3.Row]] = {}
    for r in results:
        pairs.setdefault((r["model_id"], r["item_id"]), {})[r["metric_name"]] = r

    metric = "pass_at_1" if task == "code" else "exact_match"
    for rows in pairs.values():
        first = rows.get(metric) or next(iter(rows.values()))
        if first["error"]:
            _add_answer(db, run, first, rows, None, "failed")
            continue
        text = _full_text(db, first)
        answer_id = _add_answer(db, run, first, rows, text if text is not None else first["raw_output"], "answered")
        if text is None:
            check = Check("unchecked", "Part of this answer was not kept, so it could not be checked again.")
        elif task == "code":
            check = _or_unchecked(lambda: _check_code(text, first["context"]))
        else:
            check = _or_unchecked(lambda: check_answer(task, text, first["expected_output"], first["input"], labels))

        before = f" It was scored {first['score']} before." if metric in rows else ""
        _add_check(db, answer_id, Check(check.result, check.reason + before, check.found))
        names = [metric]
        if metric == "exact_match" and _LETTER.fullmatch(first["expected_output"].strip()):
            names.append("f1")
        for name in names:
            _update_row(db, rows.get(name), check.result)
        if "pass_at_3" in rows:
            _check_other_attempts(db, run, first, rows["pass_at_3"], check)


def _or_unchecked(check: Callable[[], Check]) -> Check:
    """One odd answer must not keep a person from every run they have."""
    try:
        return check()
    except Exception as error:
        logger.exception("An old answer could not be checked")
        return Check("unchecked", f"This answer could not be checked again. Reason: {type(error).__name__}: {error}")


def _check_code(text: str, context: str | None) -> Check:
    tests = json.loads(context or "{}").get("tests")
    if not tests:
        return Check("unchecked", "This question has no tests to run.")
    ran = run_code(text, tests)
    result = "right" if ran.passed else "unchecked" if ran.reason == "no_sandbox" else "wrong"
    return Check(result, "All tests passed." if ran.passed else ran.detail or ran.reason)


def _check_other_attempts(db: sqlite3.Connection, run: sqlite3.Row, first: sqlite3.Row, row: sqlite3.Row, check: Check) -> None:
    """pass@3: did any of the three attempts pass? Unknown if none did and some are lost."""
    found = [check.result]
    for attempt in (1, 2):
        text = _saved_text(db, first["model"], first["input"], attempt)
        if text is None:
            found.append("unchecked")
            continue
        other = _or_unchecked(lambda: _check_code(text, first["context"]))
        _add_check(db, _add_answer(db, run, first, {}, text, "answered", trial=attempt), other)
        found.append(other.result)
    _update_row(db, row, "right" if "right" in found else "unchecked" if "unchecked" in found else "wrong")


def _add_answer(db: sqlite3.Connection, run: sqlite3.Row, first: sqlite3.Row, rows: dict[str, sqlite3.Row],
                text: str | None, status: str, trial: int = 0) -> int:
    def number(name: str) -> float | None:
        return rows[name]["score"] if name in rows and not rows[name]["error"] else None

    return db.execute(
        "INSERT INTO answers (run_id, model_id, item_id, trial, text, status, prompt_tokens, output_tokens, "
        "tokens_per_second, total_s, settings, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (run["id"], first["model_id"], first["item_id"], trial, text, status, number("prompt_tokens"), number("output_tokens"),
         number("tokens_per_second"), number("total_latency_s"), json.dumps({"from_old_run": True}), run["timestamp"]),
    ).lastrowid


def _add_check(db: sqlite3.Connection, answer_id: int, check: Check) -> None:
    db.execute(
        "INSERT INTO checks (answer_id, name, result, reason, found, decided_by, rule_version, created_at) "
        "VALUES (?, 'correct', ?, ?, ?, 'rule', ?, ?)",
        (answer_id, check.result, check.reason, check.found, RULE_VERSION, datetime.now().astimezone().isoformat()))


def _update_row(db: sqlite3.Connection, row: sqlite3.Row | None, result: str) -> None:
    """The older table has no word for unclear, so such a row is left out of averages instead."""
    if row is None:
        return
    if result in ("right", "wrong"):
        db.execute("UPDATE eval_results SET score = ? WHERE id = ?", (float(result == "right"), row["id"]))
    else:
        db.execute("UPDATE eval_results SET error = 1 WHERE id = ?", (row["id"],))
