"""
Decide whether an answer is right, wrong or unclear, from its text alone.

Unclear is never counted as wrong: when the words do not settle it, say so and
let a person decide. Raise RULE_VERSION whenever a rule changes a decision.
"""
import re
from dataclasses import dataclass
from typing import Literal

Result = Literal["right", "wrong", "unclear", "unchecked"]
RULE_VERSION = 1

NEAR_THE_END = 250  # characters
TOLERANCE = 1e-6


@dataclass(frozen=True)
class Check:
    result: Result
    reason: str
    found: str | None = None


_EMPTY = Check("wrong", "The answer is empty.")


# ── Negation ──────────────────────────────────────────────

_NEGATIONS = {"not", "never", "no", "nor", "neither", "cannot", "without"}


def _negated(words_before: list[str]) -> bool:
    return any(w in _NEGATIONS or w.endswith("n't") for w in words_before[-3:])


# ── Numbers ───────────────────────────────────────────────

_DIGITS = r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?|\.\d+"
# A minus is a sign only when it touches the number and follows no word or digit:
# "10-3" is subtraction and "- 3 apples" is a bullet.
_NUMBER = re.compile(
    r"(?<![\w.])(?P<sign>-?)\$?(?:"
    r"(?P<whole>\d+) (?P<mtop>\d+)/(?P<mbottom>\d+)"
    rf"|(?P<top>{_DIGITS})/(?P<bottom>{_DIGITS})"
    rf"|(?P<plain>{_DIGITS}))"
)
_FRACTION = re.compile(r"\\[dt]?frac\s*\{\s*([^{}]+?)\s*\}\s*\{\s*([^{}]+?)\s*\}")


def _plain_maths(text: str) -> str:
    text = text.replace("\u2212", "-").replace("{,}", ",").replace("\\$", "$")
    text = re.sub(r"(?<=\d)\s*(?=\\[dt]?frac)", " ", text)  # 3\frac{1}{2} is 3 1/2
    text = _FRACTION.sub(r"\1/\2", text)
    return re.sub(r"\\[,;:! ]", "", text)


def _float(text: str) -> float:
    return float(text.replace(",", ""))


def _numbers(text: str) -> list[tuple[float, str, int]]:
    """Every number in the text as (value, as written, position)."""
    found = []
    for m in _NUMBER.finditer(text):
        if m["whole"]:
            top, bottom = float(m["mtop"]), float(m["mbottom"])
            value = float(m["whole"]) + top / bottom if bottom else None
        elif m["top"]:
            top, bottom = _float(m["top"]), _float(m["bottom"])
            value = top / bottom if bottom else None
        else:
            value = _float(m["plain"])
        if value is None:
            continue
        found.append((-value if m["sign"] else value, m.group().strip(), m.start()))
    return found


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= TOLERANCE * max(1.0, abs(b))


def _expected_number(expected: str) -> float | None:
    text = _plain_maths(expected).strip().rstrip("%.").strip()
    numbers = _numbers(text)
    if len(numbers) == 1 and numbers[0][1] == text:
        return numbers[0][0]
    return None


def check_number(answer: str, expected: str) -> Check:
    target = _expected_number(expected)
    if target is None:
        return check_fact(answer, expected)
    if not answer.strip():
        return _EMPTY
    text = _plain_maths(answer).rstrip()
    numbers = _numbers(text)
    if not numbers:
        return Check("wrong", "The answer has no number in it.")
    value, written, _ = numbers[-1]
    if _same(value, target):
        return Check("right", "The final number is the expected one.", written)
    if any(_same(v, target) and pos >= len(text) - NEAR_THE_END for v, _, pos in numbers):
        return Check("unclear", "The expected number is near the end, but it is not the final number.", written)
    return Check("wrong", "The final number is not the expected one.", written)


# ── Words ─────────────────────────────────────────────────

_ARTICLES = {"a", "an", "the"}
_TOKEN = re.compile(r"(?<!\w)-?\d+(?:,\d{3})*(?:\.\d+)?(?!\w)|[^\W_]+(?:'[^\W_]+)*")


def _tokens(text: str) -> list[str]:
    text = text.casefold().replace("\u2019", "'").replace("\u2212", "-")
    out = []
    for token in _TOKEN.findall(text):
        if token[-1].isdigit():
            token = token.replace(",", "")
        elif token.endswith("'s"):
            token = token[:-2]
        if token not in _ARTICLES:
            out.append(token)
    return out


def _places(needle: list[str], words: list[str]) -> list[int]:
    """Where the needle starts in the words, as whole words."""
    size = len(needle)
    if not size:
        return []
    return [i for i in range(len(words) - size + 1) if words[i:i + size] == needle]


def check_fact(answer: str, expected: str) -> Check:
    if not answer.strip():
        return _EMPTY
    target = _tokens(expected)
    if not target:  # nothing but articles or punctuation: only the same text will do
        same = answer.strip().casefold() == expected.strip().casefold()
        return Check("right", "The answer is the expected one.", answer.strip()) if same else Check(
            "unclear", "The expected answer is too short to look for in the text.")
    if _tokens(answer) == target:
        return Check("right", "The answer is the expected one.", answer.strip())
    sentences = [s for s in re.split(r"(?<=[.!?])\s+|\n+", answer) if _tokens(s)]
    hits = []
    for text in sentences[:1] + sentences[-1:]:
        words = _tokens(text)
        hits += [(words[:i], text.strip()) for i in _places(target, words)]
    if not hits:
        return Check("unclear", "The expected answer is not there word for word. It may be worded differently.")
    if any(_negated(before) for before, _ in hits):
        return Check("unclear", "The expected answer appears next to a word such as \"not\".", hits[0][1])
    return Check("right", "The answer contains the expected one.", hits[0][1])


# ── Labels ────────────────────────────────────────────────

def _find_phrases(answer: str, phrases: dict[str, str]) -> tuple[set[str], bool]:
    """
    Which phrases the answer uses, longest first so that a phrase inside a longer
    one does not count. Returns their keys, and whether any was negated.
    """
    words = _tokens(answer)
    used = [False] * len(words)
    found, negated = set(), False
    wanted = sorted(((_tokens(text), key) for key, text in phrases.items()), key=lambda p: -len(p[0]))
    for target, key in wanted:
        for i in _places(target, words):
            if any(used[i:i + len(target)]):
                continue
            used[i:i + len(target)] = [True] * len(target)
            found.add(key)
            denied = words[i + len(target):][:1] == ["no"]  # "Spam: No"
            negated = negated or denied or _negated(words[:i])
    return found, negated


def check_label(answer: str, expected: str, labels: list[str]) -> Check:
    if not answer.strip():
        return _EMPTY
    phrases = {" ".join(_tokens(label)): label for label in [*labels, expected]}
    found, negated = _find_phrases(answer, phrases)
    if not found:
        return Check("unclear", "None of the labels is in the answer.")
    names = " / ".join(sorted(phrases[k] for k in found))
    if len(found) > 1:
        return Check("unclear", "The answer names more than one label.", names)
    if negated:
        return Check("unclear", "The label appears next to a word such as \"not\".", names)
    if found == {" ".join(_tokens(expected))}:
        return Check("right", "The answer gives the expected label.", names)
    return Check("wrong", "The answer gives a different label.", names)


# ── Multiple choice ───────────────────────────────────────

_LETTER = re.compile(r"\W*([A-Ea-e])\W*")
_LETTER_LINE = re.compile(r"^[^\w\n]*([A-E])[^\w\n]*$", re.M)
_LETTER_MARKED = re.compile(r"(?<![\w.'\u2019])(?:([A-E])[*_]*[).:](?!\w)|\(?([a-e])\)(?!\w))")
# "The answer is a battery" does not choose A, so A must not lead into a noun.
_LETTER_CUED = re.compile(
    r"\b(?i:answer|option|choice)\b(?:\s*(?:\b(?i:is)\b|:))*[\s*_\"'(\[]*"
    r"(A(?!['\u2019\w])(?!\s+(?!(?:is|because|since|as|and|or|for)\b)[a-z])|[B-E](?!['\u2019\w]))"
)
_OPTION = re.compile(r"^\s*\(?([A-E])[).:]\s*(.+?)\s*$", re.M)


def check_choice(answer: str, expected: str, question: str) -> Check:
    if not answer.strip():
        return _EMPTY
    target = expected.strip(" ().:").upper()
    options = dict(_OPTION.findall(question))

    alone = _LETTER.fullmatch(answer)
    if alone:
        return _chosen(alone[1].upper(), target)

    letters, negated = set(), False
    for pattern in (_LETTER_LINE, _LETTER_MARKED, _LETTER_CUED):
        for m in pattern.finditer(answer):
            letters.add(next(g for g in m.groups() if g).upper())
            start = next(m.start(i) for i, g in enumerate(m.groups(), 1) if g)
            negated = negated or _negated(_tokens(answer[:start]))
    texts, text_negated = _find_phrases(answer, options)

    if not letters:
        letters, negated = texts, text_negated
    elif len(texts) == 1:
        letters |= texts  # "Vitamin A. It is <the text of B>" is not a clear A
    if not letters:
        return Check("unclear", "No choice could be read from the answer.")
    if len(letters) > 1:
        return Check("unclear", "The answer points to more than one choice.", ", ".join(sorted(letters)))
    if negated:
        return Check("unclear", "The choice appears next to a word such as \"not\".", next(iter(letters)))
    return _chosen(next(iter(letters)), target)


def _chosen(letter: str, target: str) -> Check:
    if letter == target:
        return Check("right", "It chose the expected option.", letter)
    return Check("wrong", "It chose a different option.", letter)


# ── Which rule ────────────────────────────────────────────

_YES_NO = ["yes", "no"]


def check_answer(task_type: str, answer: str, expected: str, question: str, labels: list[str]) -> Check:
    if task_type not in ("reasoning", "classification", "knowledge", "safety", "qa", "rag"):
        return Check("unchecked", "This task has no right or wrong answer to check by rule.")
    plain = expected.strip()
    if plain.strip(".").casefold() in _YES_NO:
        return check_label(answer, plain.strip("."), _YES_NO)
    if task_type == "reasoning":
        return check_number(answer, expected)
    if task_type in ("classification", "knowledge", "safety") and re.fullmatch(r"\(?[A-Ea-e][).]?", plain):
        return check_choice(answer, expected, question)
    if task_type == "classification":
        return check_label(answer, expected, labels)
    return check_fact(answer, expected)
