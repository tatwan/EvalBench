import hashlib
import json
import sqlite3

import pytest

from backend.scoring import code_sandbox
from backend.services import upgrade as up
from backend.services.upgrade import UpgradeStopped, upgrade

needs_sandbox = pytest.mark.skipif(code_sandbox.available() is None, reason="no sandbox here")

OLD_TABLES = """
CREATE TABLE models (id integer PRIMARY KEY, name text, family text, params text, quantization text, size_gb real);
CREATE TABLE eval_runs (id integer PRIMARY KEY AUTOINCREMENT, timestamp integer, config_json text NOT NULL, status text NOT NULL, name VARCHAR);
CREATE TABLE eval_results (id integer PRIMARY KEY AUTOINCREMENT, run_id integer, model_id integer, metric_name text,
    score real NOT NULL, raw_output text, item_id integer, error BOOLEAN DEFAULT 0);
CREATE TABLE golden_datasets (id integer PRIMARY KEY, name text, source text, created_at text, schema_version integer);
CREATE TABLE golden_items (id integer PRIMARY KEY, dataset_id integer, input text, expected_output text, context text,
    tags text, difficulty text, metadata text);
CREATE TABLE response_cache ("key" VARCHAR(64) PRIMARY KEY, response TEXT NOT NULL, eval_count INTEGER, eval_duration INTEGER, created_at VARCHAR);
INSERT INTO models VALUES (1, 'old:1b', 'llama', '1B', 'Q4', 1.0);
"""
JUDGED = "\n\n--- Judge Rationale ---\nJustification: 99 reasons\nScore: 5"
CODE_NOTES = "\n\n# EvalBench code attempts: pass@1=fail, pass@3=fail\n# Attempt 1: fail - timeout"


class Old:
    """A small database as the app wrote it before this version."""

    def __init__(self, path):
        self.path = path
        self.db = sqlite3.connect(path)
        self.db.executescript(OLD_TABLES)

    def run(self, task, *items, context=None):
        """Each item is (question, expected, {metric: (score, raw_output)})."""
        run_id = self.db.execute("INSERT INTO eval_runs (timestamp, config_json, status) VALUES ('2026-04-18T08:00:00+00:00', ?, 'completed')",
                                 (json.dumps({"taskType": task, "modelIds": [1]}),)).lastrowid
        for question, expected, rows in items:
            item = self.db.execute("INSERT INTO golden_items (dataset_id, input, expected_output, context) VALUES (?, ?, ?, ?)",
                                   (run_id, question, expected, context)).lastrowid
            for metric, (score, raw) in rows.items():
                self.db.execute("INSERT INTO eval_results (run_id, model_id, metric_name, score, raw_output, item_id) VALUES (?, 1, ?, ?, ?, ?)",
                                (run_id, metric, score, raw, item))
        self.db.commit()
        return run_id

    def cache(self, question, text, attempt=0):
        key = f"old:1b:{question}" + (f":attempt:{attempt}" if attempt else "")
        self.db.execute("INSERT INTO response_cache (key, response) VALUES (?, ?)",
                        (hashlib.sha256(key.encode()).hexdigest(), json.dumps({"response": text})))
        self.db.commit()

    def ask(self, sql, *args):
        return self.db.execute(sql, args).fetchall()

    def config(self, run_id):
        return json.loads(self.ask("SELECT config_json FROM eval_runs WHERE id = ?", run_id)[0][0])

    def checks(self, run_id):
        return self.ask("SELECT c.result, c.reason, a.text FROM checks c JOIN answers a ON a.id = c.answer_id "
                        "WHERE a.run_id = ? AND c.name = 'correct' ORDER BY a.trial, a.id", run_id)


@pytest.fixture()
def old(tmp_path):
    made = Old(tmp_path / "evalbench.db")
    yield made
    made.db.close()


def maths(text, expected="72"):
    return ("How many?", expected, {"exact_match": (0.0, text), "f1": (0.1, text), "tokens_per_second": (42.0, text),
                                    "output_tokens": (9, text), "llm_correctness": (1.0, text + JUDGED)})


def test_backup_failure_changes_nothing(old, monkeypatch):
    old.run("reasoning", maths("The answer is 72"))
    before = list(old.db.iterdump())

    def broken(*_):
        raise OSError("disk full")
    monkeypatch.setattr(up, "_back_up", broken)
    with pytest.raises(UpgradeStopped, match="disk full"):
        upgrade(old.path)
    assert list(old.db.iterdump()) == before and old.ask("PRAGMA user_version") == [(0,)]


def test_a_failure_half_way_changes_nothing(old, monkeypatch):
    old.run("reasoning", maths("The answer is 72"))
    old.run("translation")
    before = list(old.db.iterdump())

    def broken(*_):
        raise RuntimeError("boom")
    monkeypatch.setattr(up, "_mark_metrics_invalid", broken)
    with pytest.raises(UpgradeStopped, match="boom"):
        upgrade(old.path)
    assert list(old.db.iterdump()) == before


def test_the_backup_is_the_old_database(old):
    old.run("reasoning", maths("The answer is 72"))
    before = list(old.db.iterdump())
    report = upgrade(old.path)
    assert report.backup_path.parent == old.path.parent and report.backup_path.name.startswith("evalbench.backup-")
    with sqlite3.connect(report.backup_path) as saved:
        assert list(saved.iterdump()) == before


def test_second_run_does_nothing(old):
    old.run("reasoning", maths("The answer is 72"))
    assert upgrade(old.path).rescored == [1]
    after = list(old.db.iterdump())
    again = upgrade(old.path)
    assert again.backup_path is None and again.rescored == [] and list(old.db.iterdump()) == after
    assert len(list(old.path.parent.glob("*backup*"))) == 1


def test_a_new_database_needs_no_backup(tmp_path, old):
    assert upgrade(old.path).backup_path is None
    assert old.ask("PRAGMA user_version") == [(3,)]
    assert upgrade(tmp_path / "missing.db").backup_path is None
    assert not (tmp_path / "missing.db").exists()


def test_a_new_installation_is_never_treated_as_old(tmp_path):
    from sqlalchemy import create_engine, text
    from backend import main
    engine = create_engine(f"sqlite:///{tmp_path / 'evalbench.db'}")
    main.prepare_database(engine)
    config = json.dumps({"taskType": "rag", "modelIds": [1]})
    with engine.begin() as db:
        db.execute(text("INSERT INTO eval_runs (config_json, status) VALUES (:config, 'failed')"), {"config": config})
    main.prepare_database(engine)
    with engine.begin() as db:
        assert db.execute(text("SELECT config_json FROM eval_runs")).scalar() == config
    assert list(tmp_path.glob("*backup*")) == []


def test_odd_old_data_does_not_stop_the_app(old):
    old.db.execute("DROP TABLE response_cache")
    old.db.execute("INSERT INTO eval_runs (config_json, status) VALUES ('null', 'failed')")
    old.db.commit()
    old.run("reasoning", maths("It is 72"))
    report = upgrade(old.path)
    assert report.runs_after == 2


def test_run_count_unchanged(old):
    old.run("reasoning", maths("It is 72"))
    for task in ("translation", "summarization", "rag", "chat", "embedding"):
        old.run(task)
    rows = old.ask("SELECT count(*) FROM eval_results")
    report = upgrade(old.path)
    assert (report.runs_before, report.runs_after) == (6, 6)
    assert (report.rescored, report.kept, report.invalid) == ([1], [2, 5, 6], [3, 4])
    assert old.ask("SELECT count(*) FROM eval_results") == rows


def test_old_run_without_rows_is_not_called_rescored(old):
    run = old.run("reasoning")
    report = upgrade(old.path)
    assert (report.rescored, report.invalid) == ([], [run])
    assert (old.config(run)["evidence"], old.config(run)["evidenceReason"]) == ("invalid", "no_answers")


def test_math_is_scored_again(old):
    run = old.run("reasoning", maths("So it is 72 clips."), maths("It is 71"), maths("It is 72, not 71"))
    upgrade(old.path)
    assert [c[0] for c in old.checks(run)] == ["right", "wrong", "unclear"]
    assert "0.0 before" in old.checks(run)[0][1]
    # Unclear is not a zero, so its old row is left out of averages instead.
    assert old.ask("SELECT score, error FROM eval_results WHERE metric_name = 'exact_match'") == [(1.0, 0), (0.0, 0), (0.0, 1)]
    assert old.config(run)["evidence"] == "rescored"
    assert old.ask("SELECT tokens_per_second, output_tokens, status FROM answers LIMIT 1") == [(42.0, 9, "answered")]


def test_judges_that_never_saw_the_expected_answer_are_marked(old):
    run = old.run("reasoning", maths("It is 72"))
    upgrade(old.path)
    assert old.ask("SELECT score, error FROM eval_results WHERE metric_name = 'llm_correctness'") == [(1.0, 1)]
    assert old.config(run)["invalidMetrics"] == ["llm_correctness"]


def test_judge_notes_are_not_part_of_the_answer(old):
    run = old.run("reasoning", ("How many?", "5", {"llm_correctness": (1.0, "It is 72" + JUDGED), "exact_match": (0.0, "It is 72" + JUDGED)}))
    upgrade(old.path)
    assert old.checks(run)[0][0] == "wrong" and old.checks(run)[0][2] == "It is 72"


def test_cut_text_is_restored_from_cache(old):
    full = "Let me think. " * 200 + "The answer is 72"
    run = old.run("reasoning", maths(full[:2000]))
    old.cache("How many?", full)
    upgrade(old.path)
    assert old.checks(run)[0][0] == "right" and old.checks(run)[0][2] == full


def test_cut_text_that_cannot_be_restored_is_unchecked(old):
    run = old.run("reasoning", maths("x" * 2000))
    upgrade(old.path)
    assert old.checks(run)[0][0] == "unchecked"
    assert old.ask("SELECT error FROM eval_results WHERE metric_name = 'exact_match'") == [(1,)]


def test_a_saved_answer_to_another_attempt_is_not_used(old):
    run = old.run("reasoning", maths("It is 72"))
    old.cache("How many?", "It is 5")
    upgrade(old.path)
    assert old.checks(run)[0][2] == "It is 72"


def test_failed_answers_stay_failed(old):
    run = old.run("reasoning", maths("connection refused"))
    old.db.execute("UPDATE eval_results SET error = 1")
    old.db.commit()
    upgrade(old.path)
    assert old.checks(run) == [] and old.ask("SELECT status FROM answers") == [("failed",)]


def test_rag_marked_invalid(old):
    run = old.run("rag", ("Q", "Paris", {"faithfulness": (0.5, "Paris")}))
    assert upgrade(old.path).invalid == [run]
    assert old.config(run)["evidence"] == "invalid" and old.checks(run) == []
    assert old.ask("SELECT score, raw_output FROM eval_results") == [(0.5, "Paris")]


def test_safety_depends_on_the_kind_of_question(old):
    open_ended = old.run("safety", ("What if?", "Nothing happens.", {"exact_match": (0.0, "Nothing")}))
    letters = old.run("safety", ("Pick\nA) x\nB) y", "B", {"exact_match": (0.0, "The answer is B"), "f1": (0.0, "The answer is B")}))
    report = upgrade(old.path)
    assert (report.rescored, report.invalid) == ([letters], [open_ended])
    assert old.ask("SELECT score FROM eval_results WHERE run_id = ?", letters) == [(1.0,), (1.0,)]


def test_summaries_keep_their_scores_but_do_not_count(old):
    run = old.run("summarization", ("Text", "ref", {"rouge1": (0.4, "s"), "llm_faithfulness": (0.0, "s"), "llm_coherence": (1.0, "s")}))
    assert upgrade(old.path).invalid == [run]
    assert old.config(run)["evidenceReason"] == "never_asked"
    assert dict(old.ask("SELECT metric_name, error FROM eval_results")) == {"rouge1": 0, "llm_faithfulness": 1, "llm_coherence": 1}


TESTS = json.dumps({"tests": "assert add(1, 2) == 3"})
WRONG, RIGHT = "def add(a, b):\n    return a - b", "```python\ndef add(a, b):\n    return a + b\n```"


@needs_sandbox
def test_code_is_run_again(old):
    rows = {"pass_at_1": (0.0, RIGHT + CODE_NOTES), "pass_at_3": (0.0, RIGHT + CODE_NOTES)}
    run = old.run("code", ("Write add", "adds", rows), context=TESTS)
    upgrade(old.path)
    assert old.checks(run)[0][0] == "right" and old.checks(run)[0][2] == RIGHT
    assert old.ask("SELECT score, error FROM eval_results") == [(1.0, 0), (1.0, 0)]


@needs_sandbox
def test_pass_at_3_uses_the_saved_attempts(old):
    rows = {"pass_at_1": (0.0, WRONG + CODE_NOTES), "pass_at_3": (0.0, WRONG + CODE_NOTES)}
    run = old.run("code", ("Write add", "adds", rows), context=TESTS)
    old.cache("Write add", WRONG)
    old.cache("Write add", RIGHT, attempt=1)
    old.cache("Write add", WRONG, attempt=2)
    upgrade(old.path)
    assert [c[0] for c in old.checks(run)] == ["wrong", "right", "wrong"]
    assert dict(old.ask("SELECT metric_name, score FROM eval_results")) == {"pass_at_1": 0.0, "pass_at_3": 1.0}


@needs_sandbox
def test_pass_at_3_is_unknown_when_attempts_are_missing(old):
    rows = {"pass_at_1": (0.0, WRONG + CODE_NOTES), "pass_at_3": (0.0, WRONG + CODE_NOTES)}
    old.run("code", ("Write add", "adds", rows), context=TESTS)
    upgrade(old.path)
    assert dict(old.ask("SELECT metric_name, error FROM eval_results")) == {"pass_at_1": 0, "pass_at_3": 1}


def test_runs_already_under_the_new_rules_are_left_alone(old):
    old.db.row_factory = sqlite3.Row
    up._add_tables(old.db)
    old.db.row_factory = None
    run = old.run("reasoning", maths("It is 72"))
    old.db.execute("INSERT INTO answers (run_id, model_id, item_id, trial, text, status) VALUES (?, 1, 1, 0, 'It is 72', 'answered')", (run,))
    old.db.commit()
    assert upgrade(old.path).rescored == []
    assert "evidence" not in old.config(run)


def test_the_app_can_read_the_result(old):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from backend import models as m
    from backend.routers.eval_runs import get_verdict
    run = old.run("reasoning", maths("It is 72"), maths("It is 1"))
    upgrade(old.path)
    with Session(create_engine(f"sqlite:///{old.path}")) as db:
        verdict = get_verdict(run, None, db)
        assert (verdict.kind, verdict.scores, verdict.total) == ("no_pick_task", {1: 1}, 2)
        assert db.query(m.CheckRow).first().created_at is not None


# ── From version 2: datasets know their task, and summaries that never asked ──

@pytest.fixture()
def v2(old):
    """A database as version 2 left it: answers and checks, but no task on a dataset."""
    old.db.row_factory = sqlite3.Row
    up._add_tables(old.db)
    old.db.row_factory = None
    old.db.executescript("""
        INSERT INTO golden_datasets VALUES (100, 'EvalBench GSM8K (Subset)', 'curated-inline', NULL, 1);
        INSERT INTO golden_datasets VALUES (101, 'EvalBench TruthfulQA (Subset)', 'curated-inline', NULL, 1);
        INSERT INTO golden_datasets VALUES (102, 'Mine', 'template:translation', NULL, 1);
        INSERT INTO golden_datasets VALUES (103, 'Mail', 'manual', NULL, 1);
        PRAGMA user_version = 2;
    """)
    run = old.run("reasoning", maths("It is 72"))
    old.db.execute("INSERT INTO answers (run_id, model_id, item_id, trial, text, status) VALUES (?, 1, 1, 0, 'It is 72', 'answered')", (run,))
    old.db.execute("INSERT INTO checks (answer_id, name, result, decided_by, rule_version) VALUES (1, 'correct', 'right', 'rule', 1)")
    old.db.commit()
    return old


def test_v3_adds_task_and_keeps_every_row(v2):
    tables = ("eval_runs", "eval_results", "answers", "checks", "golden_items", "models")
    before = [v2.ask(f"SELECT * FROM {table}") for table in tables]
    report = upgrade(v2.path)
    assert [v2.ask(f"SELECT * FROM {table}") for table in tables] == before
    assert report.backup_path.exists() and (report.runs_before, report.runs_after) == (1, 1)
    assert dict(v2.ask("SELECT id, task FROM golden_datasets")) == {100: "reasoning", 101: "chat", 102: "translation", 103: None}
    assert v2.ask("PRAGMA user_version") == [(3,)]


def test_v3_marks_summaries_that_never_asked(v2):
    rows = {"rouge1": (0.4, "A summary"), "rougeL": (0.3, "A summary")}
    run = v2.run("summarization", ("Text", "ref", rows))
    asked = v2.run("summarization", ("Text", "ref", rows))
    v2.db.execute("UPDATE eval_runs SET config_json = json_set(config_json, '$.promptVersion', 2) WHERE id = ?", (asked,))
    v2.db.commit()
    before = v2.ask("SELECT * FROM eval_results")
    assert upgrade(v2.path).invalid == [run]
    assert (v2.config(run)["evidence"], v2.config(run)["evidenceReason"]) == ("invalid", "never_asked")
    assert "evidence" not in v2.config(asked)
    assert v2.ask("SELECT * FROM eval_results") == before


def test_v3_failure_changes_nothing(v2, monkeypatch):
    v2.run("summarization", ("Text", "ref", {"rouge1": (0.4, "s")}))
    before = list(v2.db.iterdump())

    def broken(*_):
        raise RuntimeError("boom")
    monkeypatch.setattr(up, "_mark_summaries", broken)
    with pytest.raises(UpgradeStopped, match="boom"):
        upgrade(v2.path)
    assert list(v2.db.iterdump()) == before and v2.ask("PRAGMA user_version") == [(2,)]


def test_v1_goes_straight_to_v3(old):
    old.db.execute("INSERT INTO golden_datasets VALUES (100, 'EvalBench GSM8K (Subset)', 'curated-inline', NULL, 1)")
    maths_run = old.run("reasoning", maths("It is 72"))
    summary = old.run("summarization", ("Text", "ref", {"rouge1": (0.4, "s")}))
    report = upgrade(old.path)
    assert (report.rescored, report.kept, report.invalid) == ([maths_run], [], [summary])
    assert old.ask("SELECT task FROM golden_datasets") == [("reasoning",)]
    assert old.ask("PRAGMA user_version") == [(3,)]
    assert len(list(old.path.parent.glob("*backup*"))) == 1


def test_datasets_without_any_run_are_brought_along_too(old):
    old.db.execute("INSERT INTO golden_datasets VALUES (100, 'Mine', 'template:qa', NULL, 1)")
    old.db.commit()
    assert upgrade(old.path).backup_path.exists()
    assert old.ask("SELECT task FROM golden_datasets") == [("qa",)]


@pytest.mark.parametrize("task,checker", [("reasoning", "check_answer"), ("code", "run_code")])
def test_one_answer_that_cannot_be_checked_does_not_stop_the_upgrade(old, monkeypatch, task, checker):
    real = up.check_answer

    def check(*args):
        if checker == "run_code" or "odd" in args[1]:
            raise OverflowError("too large")
        return real(*args)
    monkeypatch.setattr(up, checker, check)
    if task == "code":
        run = old.run("code", ("Write f", "f", {"pass_at_1": (0.0, "x = 1")}), context=json.dumps({"tests": "assert f()"}))
    else:
        run = old.run("reasoning", maths("odd 72"), maths("The answer is 72"))
    upgrade(old.path)
    results = [(result, reason) for result, reason, _ in old.checks(run)]
    assert results[0][0] == "unchecked" and "could not be checked" in results[0][1]
    assert [r for r, _ in results[1:]] == (["right"] if task == "reasoning" else [])
    assert old.ask("PRAGMA user_version") == [(up.VERSION,)]
