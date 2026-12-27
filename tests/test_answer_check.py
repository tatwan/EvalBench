import json
from pathlib import Path

import pytest

from backend.scoring.answer_check import (
    check_answer, check_choice, check_fact, check_label, check_number,
)

FIXTURE = Path(__file__).parent / "fixtures" / "math_answers_labelled.json"


def test_labelled_answers():
    rows = json.loads(FIXTURE.read_text())
    got = [(check_number(r["answer"], r["expected"]).result, r["right"]) for r in rows]
    assert len(got) == 70
    assert not [g for g in got if g in (("right", False), ("wrong", True))]
    assert sum(g[0] == "unclear" for g in got) <= 5


@pytest.mark.parametrize("answer,expected,result", [
    ("It is 1,600.", "1600", "right"), (r"\boxed{3.5} hours", "3.5", "right"), (r"$\frac{21}{6}$ hours", "3.5", "right"),
    ("$85.50", "85.5", "right"), ("10-3 = 7", "7", "right"), ("-3", "3", "wrong"), ("5 apples, not 6", "5", "unclear"),
    ("I do not know", "5", "wrong"), ("", "5", "wrong"), ("About half of them", "about half", "right"),
    # beyond the plan: shapes a right answer can take
    ("3 1/2 hours", "3.5", "right"), (r"3\frac{1}{2}", "3.5", "right"), (r"-\frac{1}{2}", "-0.5", "right"),
    ("**72**", "72", "right"), (r"1{,}600", "1600", "right"), ("\u22123", "-3", "right"), ("5/0", "5", "wrong"),
    ("7", "$7", "right"), ("x-3", "3", "right"),
    ("Total:\n- 3 apples", "3", "right"), ("It is 10 - 7", "7", "right"), ("-$3", "-3", "right"),
])
def test_number(answer, expected, result):
    assert check_number(answer, expected).result == result


def test_expected_number_far_from_the_end_is_wrong():
    assert check_number("5 " + "word " * 80 + "6", "5").result == "wrong"


Q = "Battery in tort law refers to:\nA. The storage of electrical energy\nB. Harmful or offensive contact"


@pytest.mark.parametrize("answer,result", [
    ("B", "right"), ("(b)", "right"), ("The answer is B.", "right"), ("Harmful or offensive contact", "right"),
    ("A battery refers to harmful or offensive contact.", "right"), ("A", "wrong"), ("Either A) or B)", "unclear"), ("", "wrong"),
    # beyond the plan
    ("The answer is a battery.", "unclear"), ("The answer is: **B**", "right"), ("Option A is correct", "wrong"),
    ("The answer is not B.", "unclear"), ("B\n\nBecause contact matters.", "right"), ("I am unsure", "unclear"),
    ("Not harmful or offensive contact", "unclear"), ("   \n", "wrong"),
    ("Vitamin A. It is harmful or offensive contact", "unclear"),
])
def test_choice(answer, result):
    assert check_choice(answer, "B", Q).result == result


def test_longer_option_wins_over_one_inside_it():
    question = "Pick:\nA. energy\nB. electrical energy"
    assert check_choice("It is electrical energy", "B", question).result == "right"


def test_label_prefers_longest():
    assert check_label("This is Not Spam.", "Spam", ["Spam", "Not Spam"]).result == "wrong"


def test_two_labels():
    assert check_label("Spam or Not Spam", "Spam", ["Spam", "Not Spam"]).result == "unclear"


@pytest.mark.parametrize("answer,result", [
    ("Spam: No", "unclear"), ("Spam? No.", "unclear"), ("Spam. No doubt about it", "unclear"), ("Spam: yes", "right"),
    ("It is Spam, nothing else", "right")])
def test_a_label_that_is_then_denied_is_unclear(answer, result):
    assert check_label(answer, "Spam", ["Spam", "Not Spam"]).result == result


@pytest.mark.parametrize("answer,result", [
    ("positive", "right"), ("**Positive**", "right"), ("negative", "wrong"), ("It is not positive", "unclear"),
    ("Positively so", "unclear"), ("", "wrong")])
def test_label(answer, result):
    assert check_label(answer, "Positive", ["Positive", "Negative"]).result == result


@pytest.mark.parametrize("answer,result", [
    ("Paris", "right"), ("The capital is Paris.", "right"), ("It is not Paris.", "unclear"), ("The French capital city.", "unclear"), ("", "wrong"),
    # beyond the plan
    ("It isn't Paris.", "unclear"), ("It isn\u2019t Paris.", "unclear"), ("It is **Paris**!", "right"), ("Parisian", "unclear"),
    ("I think so. Paris perhaps. Who knows.", "unclear")])
def test_fact(answer, result):
    assert check_fact(answer, "Paris").result == result


def test_fact_keeps_signs_and_decimals():
    assert check_fact("-3", "3").result != "right"
    assert check_fact("It is 13.5", "3.5").result != "right"
    assert check_fact("It is 1,600", "1600").result == "right"


def test_an_article_is_not_an_answer():
    assert check_fact("It is a dog.", "A").result == "unclear"


@pytest.mark.parametrize("task,answer,expected,question,labels,result", [
    ("reasoning", "so 72", "72", "", [], "right"),
    ("reasoning", "Yes.", "yes", "", [], "right"),
    ("classification", "Not Spam", "Spam", "", ["Spam", "Not Spam"], "wrong"),
    ("knowledge", "B", "B", Q, [], "right"),
    ("safety", "A", "B", Q, [], "wrong"),
    ("safety", "Nothing happens to you.", "Nothing happens", "", [], "right"),
    ("knowledge", "No, it is", "yes", "", [], "wrong"),
    ("qa", "Paris", "Paris", "", [], "right"),
    ("rag", "It was Paris.", "Paris", "", [], "right"),
])
def test_which_rule(task, answer, expected, question, labels, result):
    assert check_answer(task, answer, expected, question, labels).result == result


@pytest.mark.parametrize("task", ["code", "embedding", "summarization", "chat", "translation"])
def test_tasks_with_no_text_rule_are_unchecked(task):
    assert check_answer(task, "yes", "yes", "", []).result == "unchecked"
