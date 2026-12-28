"""
Write a run to a file: CSV for a spreadsheet, Markdown to paste, JSON with everything.

One row per answer, the first attempt of each. Results are the ones the pages show,
your corrections included. Old runs that kept no answers give the rows they have.
"""
import csv
import io
import json
import re
from typing import Callable

from sqlalchemy.orm import Session

from backend.models import Answer, EvalRun, GoldenItem
from backend.schemas import RunSheet, VerdictOut
from backend.scoring.verdict import Verdict
from backend.services import answers, run_sheet, storage

_NUMBER = re.compile(r"[-+]?\d[\d,]*(\.\d+)?")
_STARTS_A_FORMULA = ("=", "+", "-", "@", "\t", "\r")
_TASKS = {"summarization": "summaries", "chat": "chat", "translation": "translation"}


def _old_rows(db: Session, run: EvalRun) -> list[dict]:
    return [{
        "model_id": r.model_id, "item_id": r.item_id, "metric_name": r.metric_name, "score": r.score,
        "raw_output": r.raw_output, "error": bool(r.error),
    } for r in storage.get_eval_results(db, run.id)]


def _rows(db: Session, run: EvalRun, sheet: RunSheet) -> list[dict]:
    """Every answer with its result and its scores, by model and then by question."""
    names = {m.id: m.name for m in sheet.models}
    cells = {c.answer_id: c for c in sheet.cells if c.answer_id}
    items = {i.id: i for i in db.query(GoldenItem).filter(GoldenItem.id.in_([i.id for i in sheet.items]))}
    scores = run_sheet.scores_of(db, run, has_answers=True)
    decided = answers.decisions_for_run(db, run.id)
    out = []
    for a in db.query(Answer).filter_by(run_id=run.id, trial=0).order_by(Answer.model_id, Answer.item_id):
        cell, check, item = cells[a.id], decided.get(a.id), items[a.item_id]
        out.append({
            "answer_id": a.id, "model_id": a.model_id, "model": names[a.model_id], "item_id": a.item_id, "question": item.input,
            "expected": item.expected_output, "text": a.text or "", "thinking": a.thinking, "status": a.status, "result": cell.result,
            "decided_by": check.decided_by if check else None, "found": check.found if check else None,
            "reason": (check.reason if check else (a.settings or {}).get("error")) or "",
            "scores": scores.get((a.model_id, a.item_id), {}), "output_tokens": a.output_tokens,
            "tokens_per_second": a.tokens_per_second, "settings": a.settings, "model_digest": a.model_digest,
        })
    return out


def _look(db: Session, run: EvalRun) -> tuple[RunSheet, Verdict]:
    results = answers.results_for_runs(db, [run])[run.id]
    return run_sheet.sheet(db, run, None, results), answers.verdict_for_run(run, results.contenders)


# ── JSON ──────────────────────────────────────────────────

def to_json(db: Session, run: EvalRun) -> str:
    sheet, verdict = _look(db, run)
    return json.dumps({
        "run_id": run.id, "status": run.status, "config": run.config_json,
        "created_at": run.timestamp.isoformat() if run.timestamp else None,
        "results": _old_rows(db, run), "answers": _rows(db, run, sheet),
        "verdict": VerdictOut.model_validate(verdict).model_dump(mode="json"),
    }, ensure_ascii=False)


# ── CSV ───────────────────────────────────────────────────

def _safe(value):
    """A spreadsheet runs a cell that starts like a formula, and these words come from a model."""
    if isinstance(value, str) and value.startswith(_STARTS_A_FORMULA) and not _NUMBER.fullmatch(value):
        return "'" + value
    return value


def to_csv(db: Session, run: EvalRun) -> str:
    rows = _rows(db, run, _look(db, run)[0])
    if rows:
        names = list(dict.fromkeys(name for row in rows for name in row["scores"]))
        header = ["run", "model", "question", "expected", "answer", "result", "decided by", "reason", *names]
        lines = [[run.id, r["model"], r["question"], r["expected"], r["text"], r["result"], r["decided_by"], r["reason"],
                  *(r["scores"].get(name) for name in names)] for r in rows]
    else:
        header = ["run_id", "model_id", "item_id", "metric_name", "score", "raw_output", "error"]
        lines = [[run.id, *(row[name] for name in header[1:])] for row in _old_rows(db, run)]
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(header)
    writer.writerows([_safe(value) for value in line] for line in lines)
    return output.getvalue()


# ── Markdown ──────────────────────────────────────────────

def _plain(text: str) -> str:
    """One line that cannot break the table or be read as HTML."""
    text = " ".join(str(text).split())
    for mark, shown in (("&", "&amp;"), ("<", "&lt;"), (">", "&gt;"), ("|", "\\|")):
        text = text.replace(mark, shown)
    return text


def _headline(sheet: RunSheet, v: Verdict) -> tuple[str, str]:
    """The verdict in short. The page has more room and says more."""
    names = {m.id: m.name for m in sheet.models}

    def got(model_id: int) -> str:
        unclear = v.unclear.get(model_id)
        return f"{v.scores[model_id]} of {v.total}" + (f", with {unclear} still unclear" if unclear else "")

    if sheet.evidence == "invalid":
        return "These old scores don't count. Run it again", "The answers were not a fair test, so their scores are left out."
    if v.wording == "scores_only" and sheet.task in _TASKS:
        return f"No pick for {_TASKS[sheet.task]}. Read and compare", "Nothing here is marked right or wrong."
    if v.wording == "scores_only":
        corrected = "corrected" if sheet.evidence == "rescored" else "unchanged"
        return f"No pick from this old run. Its scores are {corrected}", "It had no bar, and its models ran under different settings."
    if v.wording == "waiting":
        n = len(v.needs_you)
        return (f"Almost there. {n} answer{'s' if n > 1 else ''} need{'' if n > 1 else 's'} you",
                "EvalBench could not tell whether every answer is right, and it could change the pick.")
    if v.wording == "unfinished":
        return "No local model finished", "A model needs an answer to every question to get a score."
    if v.kind == "none":
        return "None of these is good enough yet", f"The best, {names[v.best]}, got {got(v.best)}. The bar is {v.bar_count}."
    pick = names[v.pick]
    if v.wording == "only":
        return f"Pick {pick}. It clears your bar", f"It got {got(v.pick)}. There is no other local model to compare it with."
    other = f"{names[v.runner_up]} got {got(v.runner_up)}"
    if v.wording == "matches":
        return f"Pick {pick}. It matches {names[v.runner_up]}", f"Both got {v.scores[v.pick]} of {v.total}, so size and speed decide."
    if v.wording == "just":
        return f"Pick {pick}, but only just", f"It got {got(v.pick)}, and {other}. That gap could be luck."
    return f"Pick {pick}. Nothing else came close", f"It got {got(v.pick)}. Next, {other}."


def _about_the_judge(sheet: RunSheet) -> list[str]:
    judge = sheet.judge
    if not judge:
        return []
    if judge.problem and not judge.measures:
        return [f"There are no judge scores. {judge.problem}"]
    if not judge.measures:
        return ["The judge was off, so there are no judge scores."]
    some = f" It scored {judge.scored} of {judge.total} answers." if judge.scored < judge.total else ""
    return [f"The scores marked “Judge” are by {judge.model}.{some}"]


def to_markdown(db: Session, run: EvalRun) -> str:
    sheet, v = _look(db, run)
    measures = [*sheet.measures, *(sheet.judge.measures if sheet.judge else [])]
    title, why = _headline(sheet, v)
    lines = [f"# {_plain(title)}", "", _plain(why), ""]
    when = f" {run.timestamp:%d %B %Y}." if run.timestamp else ""
    count = len(sheet.items)
    lines += [f"{_plain(sheet.dataset_title)}, {count} question{'' if count == 1 else 's'}. Run {run.id}.{when}", ""]
    lines += [f"- {_plain(text)}" for text in (*sheet.problems, *sheet.notes, *_about_the_judge(sheet))]
    if lines[-1] != "":
        lines.append("")

    # A column of right answers only where answers were marked.
    marked = sheet.task not in _TASKS and sheet.evidence != "invalid"
    lines += _table(
        ["Model", *(["Right"] if marked else []), "Size", "Speed", *(_plain(f"{m.label} ({m.key})") for m in measures)],
        [[_plain(m.name), *([f"{v.scores[m.id]} of {v.total}" if v.scores.get(m.id) is not None else "no score"] if marked else []),
          "cloud" if m.cloud else f"{m.size_gb:.1f} GB" if m.size_gb else "-",
          f"{m.tps:.0f} {m.speed_unit} a second" if m.tps else "-",
          *("-" if x.values.get(m.id) is None else str(round(x.values[m.id] * 100)) for x in measures)] for m in sheet.models])
    if measures:
        lines += ["", "Scores are averages, from 0 to 100. They decide nothing."]
    if marked:
        words = {"none": "no answer", "unchecked": "not checked"}
        results = {(c.item_id, c.model_id): words.get(c.result, c.result) for c in sheet.cells}
        lines += ["", *_table(["Question", "Expected", *(_plain(m.name) for m in sheet.models)], [
            [_plain(i.question), _plain(i.expected), *(results[(i.id, m.id)] for m in sheet.models)] for i in sheet.items])]
    return "\n".join(lines) + "\n"


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    return [f"| {' | '.join(row)} |" for row in (header, ["---"] * len(header), *rows)]


FORMATS: dict[str, tuple[str, Callable[[Session, EvalRun], str]]] = {
    "json": ("application/json", to_json), "csv": ("text/csv", to_csv), "md": ("text/markdown", to_markdown),
}
