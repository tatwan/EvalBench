"""
Decide whether an answer is right, wrong or unclear, from its text alone.

Unclear is never counted as wrong: when the words do not settle it, say so and
let a person decide. Raise RULE_VERSION whenever a rule changes a decision.
"""
import re
from dataclasses import dataclass
from typing import Callable, Literal

Result = Literal["right", "wrong", "unclear", "unchecked"]
RULE_VERSION = 3

NEAR_THE_END = 250  # characters
CLOSE_BY = 400  # characters: how far back the words that turn something around are looked for
TOLERANCE = 1e-6


@dataclass(frozen=True)
class Check:
    result: Result
    reason: str
    found: str | None = None


_EMPTY = Check("wrong", "The answer is empty.")


# ── Doubt ─────────────────────────────────────────────────

# Words that turn a statement around, or show that something is only being discussed.
_DOUBTS = {
    "not", "never", "no", "nor", "neither", "none", "nothing", "cannot", "without", "unlikely", "hardly", "barely", "scarcely",
    "far", "rather", "instead", "lack", "lacks", "lacking", "rule", "ruled", "eliminate", "eliminated", "exclude", "excluded",
    "reject", "rejected", "incorrect", "wrong", "false", "mistaken", "except",
}
_CONTRASTS = {"although", "though", "but", "however", "whereas"}
_VERBS = {"is", "was", "are", "were", "seems", "looks", "would", "could", "can", "does", "do", "might", "may", "must", "should"}
_CLAUSE = re.compile(r"[.!?;:,\n]|\b(?:so|therefore|thus|hence)\b", re.I)


def _doubtful(word: str) -> bool:
    return word in _DOUBTS or word.endswith("n't")


def _doubted(before: str, after: str) -> bool:
    """Whether the words around a choice take it back: "unlikely to be X", "X is wrong", "X? No"."""
    if any(map(_doubtful, _tokens(_CLAUSE.split(before[-CLOSE_BY:])[-1]))):
        return True
    following = _tokens(after[:80])
    return bool(following) and (_doubtful(following[0]) or (
        following[0] in _VERBS and any(map(_doubtful, following[1:4]))))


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
_FRACTION = re.compile(r"\\[dt]?frac\s*\{([^{}]+)\}\s*\{([^{}]+)\}")


def _plain_maths(text: str) -> str:
    text = text.replace("\u2212", "-").replace("{,}", ",").replace("\\$", "$")
    text = re.sub(r"(?<=\d)\s*(?=\\[dt]?frac)", " ", text)  # 3\frac{1}{2} is 3 1/2
    text = _FRACTION.sub(lambda m: f"{m[1].strip()}/{m[2].strip()}", text)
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


def is_one_number(expected: str) -> bool:
    return _expected_number(expected) is not None


_WORD_VALUES = {word: n for n, word in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen".split())}
_WORD_VALUES |= {word: n * 10 for n, word in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORD_SCALES = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
_WORD = "|".join([*_WORD_VALUES, *_WORD_SCALES])
_IN_WORDS = re.compile(rf"\b(?:{_WORD})(?:[\s-]+(?:and[\s-]+)?(?:{_WORD}))*\b", re.I)
_AND_A_HALF = re.compile(r"\s+and\s+a\s+half\b", re.I)
# Text can hold thousands of digits in a row. Reading only from the first of them keeps that fast, and an amount
# with more than 15 is no match for anything.
_WHOLE = r"(?<!\d)(\d{1,15})"
_A_NUMBER_AND_A_HALF = re.compile(_WHOLE + _AND_A_HALF.pattern, re.I)
_TOO_LARGE = 10 ** 15
_DECIMAL = r"(?<![\d.,])(\d{1,15}(?:\.\d{1,15})?)"
_SCALED = re.compile(_DECIMAL + r"\s*(hundred|thousand|million|billion|k|m|bn)\b", re.I)  # 2 million, $5k
_SCALES = {"hundred": 100, "thousand": 1000, "k": 1000, "million": 1_000_000, "m": 1_000_000, "billion": 10 ** 9, "bn": 10 ** 9}
_PERCENT = re.compile(_DECIMAL + r"\s*(?:\\?%|percent\b|per cent\b)", re.I)
_SPACED = re.compile(r"(?<![\d.,])(?<!\d )(\d{1,3}(?: \d{3}){1,4})(?!\d|\.\d| \d)")  # 1 000 000
_VULGAR = re.compile(r"(?:(?<!\d)(\d{1,15}))?\s?([\u00bc\u00bd\u00be])")
_VULGARS = {"\u00bc": 0.25, "\u00bd": 0.5, "\u00be": 0.75}
# Hours and minutes, dollars and cents: the large unit, the small one, and how many small ones make a large one.
_TWO_UNITS = [
    (re.compile(_WHOLE + r"\s*(?:hours?|hrs?|h)\b[\s,]*(?:and\s+)?" + _WHOLE + r"\s*(?:minutes?|mins?|m)\b", re.I), 60),
    (re.compile(_WHOLE + r"\s*(?:minutes?|mins?)\b[\s,]*(?:and\s+)?" + _WHOLE + r"\s*(?:seconds?|secs?|s)\b", re.I), 60),
    (re.compile(_WHOLE + r"\s*dollars?\b[\s,]*(?:and\s+)?" + _WHOLE + r"\s*cents?\b", re.I), 100),
]


def _otherwise_written(text: str) -> list[float]:
    """Amounts not written as one plain number: "three and a half", "3 hours and 30 minutes", "2 million", "50%"."""
    found = []
    for m in _IN_WORDS.finditer(text):
        total = part = 0
        for word in re.findall(_WORD, m.group().lower()):
            if word == "hundred":
                part = (part or 1) * 100
            elif word in _WORD_SCALES:
                total, part = total + (part or 1) * _WORD_SCALES[word], 0
            else:
                part += _WORD_VALUES[word]
            if total + part > _TOO_LARGE:
                break
        else:
            found.append(total + part + (0.5 if _AND_A_HALF.match(text, m.end()) else 0))
    found += [int(m[1]) + 0.5 for m in _A_NUMBER_AND_A_HALF.finditer(text)]
    found += [float(m[1]) * _SCALES[m[2].lower()] for m in _SCALED.finditer(text)]
    found += [float(m[1]) / 100 for m in _PERCENT.finditer(text)]
    found += [float(m[1].replace(" ", "")) for m in _SPACED.finditer(text)]
    found += [int(m[1] or 0) + _VULGARS[m[2]] for m in _VULGAR.finditer(text)]
    for pattern, small in _TWO_UNITS:
        for m in pattern.finditer(text):
            found += [int(m[1]) + int(m[2]) / small, int(m[1]) * small + int(m[2])]
    return found


# "Answer: 20 (that is 2 + 18)". Not "The answer is 3 * 6 = 18", which is still working it out.
_STATED_NUMBER = re.compile(rf"[\s$*_(\\]*((?:-)?(?:{_DIGITS})(?!/))(?![\d.,]*\d)(?!\s*(?:[-+*/=x\u00d7\u00f7\u2013^%]|\\|(?:plus|minus|times|divided)\b)(?!\*))")


def check_number(answer: str, expected: str) -> Check:
    target = _expected_number(expected)
    if target is None:
        return check_fact(answer, expected)
    if not answer.strip():
        return _EMPTY
    text = _plain_maths(answer).rstrip()
    numbers = _numbers(text)
    first_sentence = next(iter(_sentences(text)), "")
    if any(_same(v, target) for v in _otherwise_written(first_sentence) + _otherwise_written(text[-NEAR_THE_END:])):
        if not numbers or not _same(numbers[-1][0], target):
            return Check("unclear", "The expected amount seems to be there, but it is not written as one number.")
    if not numbers:
        return Check("wrong", "The answer has no number in it.")

    value, written, position = numbers[-1]
    if _same(value, target):
        if _doubted(text[:position], text[position + len(written):]):
            return Check("unclear", "The final number is the expected one, but the text may be turning it down.", written)
        said = _STATED_NUMBER.match(_final_statement(text))
        if said and not _same(_numbers(said[1])[0][0], target):
            return Check("unclear", "It states another number as its answer, and ends with the expected one.", said[1])
        return Check("right", "The final number is the expected one.", written)
    if any(_same(v, target) and pos >= len(text) - NEAR_THE_END for v, _, pos in numbers):
        return Check("unclear", "The expected number is near the end, but it is not the final number.", written)
    # Answered first, then explained at length.
    stated = [_numbers(first_sentence)[-1:], _numbers(_final_statement(text))[:1]]
    if any(_same(v, target) for found in stated for v, _, _ in found):
        return Check("unclear", "It states the expected number, but goes on to end with another.", written)
    return Check("wrong", "The final number is not the expected one.", written)


# ── Words ─────────────────────────────────────────────────

_ARTICLES = {"a", "an", "the"}
_TOKEN = re.compile(r"(?<!\w)-?\d+(?:,\d{3})*(?:\.\d+)?(?!\w)|[^\W_]+(?:['\u2019][^\W_]+)*")


def _spans(text: str) -> list[tuple[str, int, int]]:
    """Every word in plain form, with where it is."""
    out = []
    for m in _TOKEN.finditer(text.replace("\u2212", "-")):
        word = m.group().casefold().replace("\u2019", "'")
        if word[-1].isdigit():
            word = word.replace(",", "")
        elif word.endswith("'s"):
            word = word[:-2]
        out.append((word, m.start(), m.end()))
    return out


def _tokens(text: str) -> list[str]:
    return [word for word, _, _ in _spans(text) if word not in _ARTICLES]


def _places(needle: list[str], words: list[str]) -> list[int]:
    """Where the needle starts in the words, as whole words."""
    size = len(needle)
    if not size:
        return []
    return [i for i in range(len(words) - size + 1) if words[i:i + size] == needle]


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if _tokens(s)]


def _is_number(word: str) -> bool:
    return word.lstrip("-")[:1].isdigit()


def _one_of_two(words: list[str], start: int, target: list[str]) -> bool:
    """ "Paris or Lyon" is a guess between two. "100 degrees Celsius or 212 degrees Fahrenheit" is not. """
    size, end = len(target), start + len(target)
    others = []
    if words[end:end + 1] == ["or"]:
        others.append(words[end + 1:end + 1 + size])
    if start and words[start - 1] == "or":
        others.append(words[max(0, start - 1 - size):start - 1])
    return any(not (size > 1 and other and _is_number(target[0]) and _is_number(other[0]) and other[1:] != target[1:])
               for other in others)


def _compared(words: list[str], start: int, target: list[str]) -> bool:
    before, after = words[max(0, start - 2):start], words[start + len(target):]
    return before[-1:] in (["than"], ["unlike"], ["versus"], ["vs"]) or before in (["next", "to"], ["compared", "to"], ["compared", "with"]) or after == ["before"]


_EITHER = re.compile(r"([^,:?\n]+?)\s+or\s+([^,?\n]+?)\?")  # "Who was open, Tom or Jim?"


def check_fact(answer: str, expected: str, question: str = "") -> Check:
    if not answer.strip():
        return _EMPTY
    target = _tokens(expected)
    if not target:  # nothing but articles or punctuation: only the same text will do
        same = answer.strip().casefold() == expected.strip().casefold()
        return Check("right", "The answer is the expected one.", answer.strip()) if same else Check(
            "unclear", "The expected answer is too short to look for in the text.")
    whole = _tokens(answer)
    if whole == target:
        return Check("right", "The answer is the expected one.", answer.strip())
    for either in _EITHER.findall(question[-CLOSE_BY:]):
        if all(_places(_tokens(side), whole) for side in either):
            return Check("unclear", "The answer names both of the choices in the question.", answer.strip()[:200])

    sentences = _sentences(answer)
    hits = [(text, _tokens(text)) for text in sentences[:1] + sentences[-1:] if _places(target, _tokens(text))]
    if not hits:
        return Check("unclear", "The expected answer is not there word for word. It may be worded differently.")
    # "Larger than Canberra" says what something else is, so another sentence has to claim it.
    hits = [(text, words) for text, words in hits if not all(_compared(words, p, target) for p in _places(target, words))]
    if not hits:
        return Check("unclear", "The expected answer is only something else that is being compared.")
    for text, words in hits:
        around = [w for i, w in enumerate(words) if not any(p <= i < p + len(target) for p in _places(target, words))]
        if (text.rstrip(" *_\"')").endswith("?") or any(_doubtful(w) or w in _CONTRASTS for w in around)
                or any(_one_of_two(words, p, target) for p in _places(target, words))):
            return Check("unclear", "The expected answer is mentioned, but the sentence may not be claiming it.", text.strip())
    return Check("right", "The answer contains the expected one.", hits[0][0].strip())


# ── A stated final answer ─────────────────────────────────

_FINAL = re.compile(r"\b(?:answer|conclusion|classification|choice|label)\b[*_]*\s*(?:\bis\b\s*:?|:)", re.I)


def _final_statement(answer: str) -> str:
    """What follows the last "the answer is" or "Conclusion:", unless that is turned around."""
    cues = list(_FINAL.finditer(answer))
    if not cues or _doubted(answer[:cues[-1].start()], ""):
        return ""
    return answer[cues[-1].end():].strip()


def _with_final_say(check: Callable[[str], Check], answer: str) -> Check:
    """
    Weighing up several options and then stating one is a clear answer. If the whole
    text is unclear, the closing statement decides, as long as it is clear by itself.
    """
    whole = check(answer)
    if whole.result == "unclear" and (statement := _final_statement(answer)):
        final = check(statement)
        if final.result in ("right", "wrong"):
            return Check(final.result, f"{final.reason} It was stated as the final answer.", final.found)
    return whole


# ── Labels ────────────────────────────────────────────────

def _find_phrases(answer: str, phrases: dict[str, str]) -> tuple[set[str], bool]:
    """
    Which phrases the answer uses, longest first so that a phrase inside a longer
    one does not count. Returns their keys, and whether any was taken back.
    Articles count here: "not a spam filter" does not say "not spam".
    """
    spans = _spans(answer)
    words = [word for word, _, _ in spans]
    used = [False] * len(words)
    found, doubted = set(), False
    wanted = []
    for key, text in phrases.items():
        target = [word for word, _, _ in _spans(text)]
        wanted.append((target[1:] if len(target) > 1 and target[0] in _ARTICLES else target, key))
    for target, key in sorted(wanted, key=lambda p: -len(p[0])):
        for i in _places(target, words):
            end = i + len(target)
            if any(used[i:end]):
                continue
            used[i:end] = [True] * len(target)
            found.add(key)
            doubted = doubted or _doubted(answer[:spans[i][1]], answer[spans[end - 1][2]:])
    return found, doubted


def check_label(answer: str, expected: str, labels: list[str]) -> Check:
    return _with_final_say(lambda text: _label_in(text, expected, labels), answer)


def _label_in(answer: str, expected: str, labels: list[str]) -> Check:
    if not answer.strip():
        return _EMPTY
    phrases = {" ".join(_tokens(label)): label for label in [*labels, expected]}
    found, doubted = _find_phrases(answer, phrases)
    if not found:
        return Check("unclear", "None of the labels is in the answer.")
    names = " / ".join(sorted(phrases[k] for k in found))
    if len(found) > 1:
        return Check("unclear", "The answer names more than one label.", names)
    if doubted:
        return Check("unclear", "The label is mentioned next to words such as \"not\" or \"unlikely\".", names)
    if found == {" ".join(_tokens(expected))}:
        return Check("right", "The answer gives the expected label.", names)
    return Check("wrong", "The answer gives a different label.", names)


# "No information is given" does not answer no, so "no" must stand as an answer of its own.
_YES_OR_NO = re.compile(
    r"(?:\A|(?<=[\n.!?]))[^\w\n]*(?:(yes)\b(?!\s+(?:and|or)\s+no\b)"
    r"|(no)\b(?=\s*(?:[^\w\s]|\Z|\n|(?:it|they|he|she|you|we|this|that|because)\b)))", re.I)


def _check_yes_no(answer: str, expected: str) -> Check:
    def read(text: str) -> Check:
        if not text.strip():
            return _EMPTY
        said = {(yes or no).lower() for yes, no in _YES_OR_NO.findall(text)}
        if len(said) != 1:
            return Check("unclear", "The answer says both yes and no." if said else "The answer does not say yes or no.")
        found = said.pop()
        right = found == expected.lower()
        return Check("right" if right else "wrong", f"The answer is {found}.", found)
    return _with_final_say(read, answer)


# ── Multiple choice ───────────────────────────────────────

_LETTER = re.compile(r"\W*([A-Ea-e])\W*")
_LETTER_LINE = re.compile(r"^[^\w\n]*([A-E])[^\w\n]*$", re.M)
_LETTER_MARKED = re.compile(r"(?<![\w.'\u2019])(?:([A-E])[*_]*[).:](?!\w)|\(?([a-e])\)(?!\w))")
# "The answer is a battery" does not choose A, so A must not lead into a noun.
_LETTER_CUED = re.compile(
    r"\b(?i:answer|option|choice)\b(?:\s*(?:\b(?i:is)\b|:))*[\s*_\"'(\[]*"
    r"(A(?!['\u2019\w])(?!\s+(?!(?:is|because|since|as|and|or|for)\b)[a-z])|[B-E](?!['\u2019\w]))"
)
_LETTER_AFTER_VERB = re.compile(r"\b(?:is|eliminate|exclude|reject|choose|pick|select)\s+[*_(]*([B-E])(?!['\u2019\w])")
_LETTER_PAIR = re.compile(  # "A or B", "B/C"
    r"(?<![\w'\u2019])([A-E])[)*_]*\s*(?:/|,|&|\bor\b|\band\b)\s*(?:(?:option|choice)\s+)?[*_(]*([A-E])(?!['\u2019\w])")
_OPTION = re.compile(r"^\s*\(?([A-E])[).:]\s*(.+?)\s*$", re.M)
_BOXED = re.compile(r"\\boxed\s*\{((?:[^{}]|\{[^{}]*\})*)\}")
_BOX_STYLING = re.compile(r"\\(?:text|math)[a-z]*|[\s${}()\[\]]")


def _open_boxes(text: str) -> str:
    """\\boxed{\\text{B}} is (B). A box with anything but one letter is left as it is."""
    def opened(box: re.Match) -> str:
        inside = _BOX_STYLING.sub("", box[1])
        return f"({inside})" if re.fullmatch("[A-Ea-e]", inside) else box[0]
    return _BOXED.sub(opened, text)


def check_choice(answer: str, expected: str, question: str) -> Check:
    return _with_final_say(lambda text: _choice_in(text, expected, question), _open_boxes(answer))


def _choice_in(answer: str, expected: str, question: str) -> Check:
    if not answer.strip():
        return _EMPTY
    target = expected.strip(" ().:").upper()
    options = dict(_OPTION.findall(question))

    alone = _LETTER.fullmatch(answer)
    if alone:
        return _chosen(alone[1].upper(), target)

    letters, doubted = set(), False
    for pattern in (_LETTER_LINE, _LETTER_MARKED, _LETTER_CUED, _LETTER_AFTER_VERB, _LETTER_PAIR):
        for m in pattern.finditer(answer):
            for group, letter in enumerate(m.groups(), 1):
                if letter:
                    letters.add(letter.upper())
                    doubted = doubted or _doubted(answer[:m.start(group)], answer[m.end(group):])
    texts, text_doubted = _find_phrases(answer, options)

    if not letters:
        # Without a letter, the option has to be what the answer says, not something it mentions.
        said = _tokens(answer)
        if len(texts) != 1 or len(_sentences(answer)) != 1 or not _ends_with(said, _tokens(options[next(iter(texts))])):
            return Check("unclear", "No choice could be read from the answer.", ", ".join(sorted(texts)) or None)
        letters, doubted = texts, text_doubted
    elif len(texts) == 1:
        letters |= texts  # "Vitamin A. It is <the text of B>" is not a clear A
    if len(letters) > 1:
        return Check("unclear", "The answer points to more than one choice.", ", ".join(sorted(letters)))
    if doubted:
        return Check("unclear", "The choice is mentioned next to words such as \"not\" or \"wrong\".", next(iter(letters)))
    return _chosen(next(iter(letters)), target)


def _ends_with(words: list[str], ending: list[str]) -> bool:
    return bool(ending) and words[-len(ending):] == ending


def _chosen(letter: str, target: str) -> Check:
    if letter == target:
        return Check("right", "It chose the expected option.", letter)
    return Check("wrong", "It chose a different option.", letter)


# ── Which rule ────────────────────────────────────────────

def check_answer(task_type: str, answer: str, expected: str, question: str, labels: list[str]) -> Check:
    if task_type not in ("reasoning", "classification", "knowledge", "safety", "qa", "rag"):
        return Check("unchecked", "This task has no right or wrong answer to check by rule.")
    plain = expected.strip()
    if plain.strip(".").casefold() in ("yes", "no"):
        return _check_yes_no(answer, plain.strip("."))
    if task_type == "reasoning":
        return check_number(answer, expected)
    if task_type in ("classification", "knowledge", "safety") and re.fullmatch(r"\(?[A-Ea-e][).]?", plain):
        return check_choice(answer, expected, question)
    if task_type == "classification":
        return check_label(answer, expected, labels)
    return check_fact(answer, expected, question)
