"""
Read questions from a file, and say in plain words what is missing from which row.
"""
import ast
import csv
import io
import json
import re
from typing import Any

from backend.scoring.answer_check import is_one_number

INPUT_KEYS = ("input", "prompt", "question", "text", "input_text")
EXPECTED_OUTPUT_KEYS = (
    "expected_output",
    "expectedoutput",
    "expected",
    "reference",
    "answer",
    "target",
    "output",
)
CONTEXT_KEYS = ("context", "document", "metadata", "notes")
DIFFICULTY_KEYS = ("difficulty", "level")
TAGS_KEYS = ("tags", "tag")

csv.field_size_limit(20_000_000)  # a document can be long
LONG_FACT = 8  # words
FEW_LABELS = 10


def parse_dataset_import(import_format: str, content: str, task: str | None = None) -> list[dict[str, Any]]:
    """The questions in the file. With a task, each must bring what that task needs."""
    if import_format == "json":
        return _parse_json_items(content, task)
    if import_format == "csv":
        return _parse_csv_items(content, task)
    raise ValueError("Unsupported import format. Use 'json' or 'csv'.")


def _parse_json_items(content: str, task: str | None) -> list[dict[str, Any]]:
    try:
        loaded = json.loads(content.lstrip("\ufeff"))
    except json.JSONDecodeError as exc:
        raise ValueError(f"This is not valid JSON. Line {exc.lineno}, column {exc.colno}: {exc.msg}.") from exc

    items = loaded.get("items") if isinstance(loaded, dict) else loaded
    if not isinstance(items, list):
        raise ValueError("The file needs a list of questions, or an \"items\" list.")
    if not items:
        raise ValueError("There are no questions in it.")
    found = []
    for number, raw in enumerate(items, start=1):
        if not isinstance(raw, dict):
            raise ValueError(f"JSON item {number} is not a question with an answer.")
        found.append(_normalize_item(raw, f"JSON item {number}", task))
    return found


def _parse_csv_items(content: str, task: str | None) -> list[dict[str, Any]]:
    text = content.lstrip("\ufeff")
    first_line = text.split("\n", 1)[0]
    # Spreadsheets write semicolons where the comma is a decimal point.
    delimiter = "," if "," in first_line else ";" if ";" in first_line else "\t" if "\t" in first_line else ","
    try:
        reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
        names = [str(name).strip().lower() for name in reader.fieldnames or [] if name]
        if not any(key in names for key in INPUT_KEYS) or not any(key in names for key in EXPECTED_OUTPUT_KEYS):
            raise ValueError("The first line needs a column for the question and one for the expected answer, such as: question,answer")
        found = []
        for number, row in enumerate(reader, start=2):  # as a spreadsheet numbers them
            if not any(_stringify(value).strip() for value in row.values()):
                continue
            if None in row:
                raise ValueError(f"CSV row {number} has more columns than the first line. Text with a comma needs quotes around it.")
            found.append(_normalize_item(row, f"CSV row {number}", task))
    except csv.Error as exc:
        raise ValueError(f"This could not be read as CSV: {exc}.") from exc
    if not found:
        raise ValueError("There are no questions in it.")
    return found


def _normalize_item(raw_item: dict[str, Any], where: str, task: str | None) -> dict[str, Any]:
    given = {str(key).strip().lower(): value for key, value in raw_item.items()}
    question, expected = _pick_first(given, INPUT_KEYS), _pick_first(given, EXPECTED_OUTPUT_KEYS)
    if not question:
        raise ValueError(f"{where} has no question.")
    if not expected:
        raise ValueError(f"{where} has no expected answer.")

    known = {*INPUT_KEYS, *EXPECTED_OUTPUT_KEYS, *CONTEXT_KEYS, *DIFFICULTY_KEYS, *TAGS_KEYS}
    extras = {key: value for key, value in given.items() if key not in known and _stringify(value).strip()}
    if task in ("code", "embedding"):
        context = _material(given, expected)
    else:
        # Once the task is known, columns nobody asked for are not shown to a model as its document.
        context = _normalize_context(_pick_first(given, CONTEXT_KEYS, allow_blank=True), extras if task is None else {})
    item = {
        "input": question, "expected_output": expected, "context": context,
        "tags": _parse_tags(_pick_first(given, TAGS_KEYS, allow_blank=True, raw=True)),
        "difficulty": _pick_first(given, DIFFICULTY_KEYS, allow_blank=True) or None,
    }
    if problem := _what_is_missing(task, item):
        raise ValueError(f"{where} {problem}")
    return item


def _json_in(text: Any) -> Any:
    try:
        return json.loads(text) if isinstance(text, str) else text
    except json.JSONDecodeError:
        return None


def _material(given: dict[str, Any], expected: str) -> str | None:
    """What code and finding text need, from columns of their own or from the context as EvalBench keeps it."""
    kept = _json_in(_pick_first(given, CONTEXT_KEYS))
    kept = kept if isinstance(kept, dict) else {}
    tests = given.get("tests") or kept.get("tests")
    if isinstance(listed := _json_in(tests), list):
        tests = "\n".join(_stringify(t) for t in listed)
    tests = _stringify(tests).strip()
    if tests:
        return json.dumps({"tests": tests})
    candidates = _json_in(given.get("candidates") or kept.get("candidates"))
    if not isinstance(candidates, list) or not candidates:
        return None
    candidates = [_stringify(c) for c in candidates]
    index = _stringify(given.get("answer_index", kept.get("answer_index"))).strip()
    return json.dumps({"candidates": candidates, "answer_index": int(index) if index.isdigit()
                       else candidates.index(expected) if expected in candidates else -1})


def _useless(tests: str) -> str | None:
    """Tests that cannot fail would pass every answer. They are only read here, never run."""
    try:
        lines = ast.parse(tests).body
    except (SyntaxError, ValueError, RecursionError):
        return "has tests that are not Python."

    def checks(line: ast.stmt) -> bool:
        if isinstance(line, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)):
            return False  # nobody calls it here
        return any(isinstance(part, (ast.Assert, ast.Call, ast.Raise)) for part in ast.walk(line))
    return None if any(map(checks, lines)) else "has tests that never check anything. They need an assert, or a call to the function that has one."


def _what_is_missing(task: str | None, item: dict[str, Any]) -> str | None:
    context = item.get("context") or ""
    if task == "rag" and not context.strip():
        return "has no document. The model needs a text to answer from."
    if task in ("code", "embedding"):
        kept = _json_in(context)
        kept = kept if isinstance(kept, dict) else {}
        if task == "code" and not kept.get("tests"):
            return "has no tests. Code is right when its tests pass."
        if task == "code" and (problem := _useless(str(kept["tests"]))):
            return problem
        if task == "embedding":
            candidates = kept.get("candidates")
            if not candidates:
                return "has no candidates. The model needs several texts to choose from."
            if not 0 <= int(kept.get("answer_index", -1)) < len(candidates):
                return "has an expected answer that is not one of its candidates."
    return None


def check_items(task: str | None, items: list[dict[str, Any]]) -> None:
    """For questions that were written in the app."""
    for number, item in enumerate(items, start=1):
        if problem := _what_is_missing(task, item):
            raise ValueError(f"Question {number} {problem}")


_LETTER_OR_YES_NO = re.compile(r"\(?[A-E][).]?|(?:yes|no)\.?", re.I)


def doubts(task: str | None, items: list[dict[str, Any]]) -> list[str]:
    """Expected answers that do not suit the way they will be checked. Worth saying, not worth refusing."""
    answers = [item["expected_output"].strip() for item in items]

    def about(odd: list[str], what: str, then: str) -> list[str]:
        if not odd:
            return []
        example = odd[0] if len(odd[0]) <= 60 else f"{odd[0][:57]}..."
        return [f"{len(odd)} of {len(answers)} expected answers {'is' if len(odd) == 1 else 'are'} {what}, such as “{example}”. {then}"]

    if task == "reasoning":
        return about([a for a in answers if not is_one_number(a)], "not one number",
                     "Without a number, an answer is right only when it has the same words.")
    if task in ("knowledge", "safety"):
        return about([a for a in answers if not _LETTER_OR_YES_NO.fullmatch(a)], "not a letter from A to E",
                     "Without a letter, an answer is right only when it has the same words.")
    if task in ("qa", "rag"):
        return about([a for a in answers if len(a.split()) > LONG_FACT], "long",
                     "An answer is right only when it has the same words, so many will come out unclear.")
    if task == "classification":
        labels = {a.casefold() for a in answers}
        if len(labels) > FEW_LABELS or (len(answers) > 3 and len(labels) > len(answers) / 2):
            return [f"The expected answers name {len(labels)} different labels. This check is meant for a few labels that come back."]
    return []


def _pick_first(
    raw_item: dict[str, Any],
    keys: tuple[str, ...],
    *,
    allow_blank: bool = False,
    raw: bool = False,
) -> Any:
    for key in keys:
        if key not in raw_item:
            continue
        value = raw_item[key]
        if raw:
            return value
        text = _stringify(value).strip()
        if text or allow_blank:
            return text
    return None


def _normalize_context(value: Any, extras: dict[str, Any]) -> str | None:
    base_context: str | None = None
    if isinstance(value, (dict, list)):
        base_context = json.dumps(value)
    else:
        text = _stringify(value).strip()
        base_context = text or None

    if not extras:
        return base_context
    if base_context:
        return base_context
    return json.dumps(extras)


def _parse_tags(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (dict, list)):
        return value

    text = _stringify(value).strip()
    if not text:
        return None

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        parts = [part.strip() for part in text.split(",") if part.strip()]
        return parts or text


def _stringify(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value)
    return str(value)
