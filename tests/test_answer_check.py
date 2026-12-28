import time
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


@pytest.mark.parametrize("answer,result", [
    ("A) is about energy.\n\n### Correct Answer: **B. Harmful or offensive contact**.", "right"),
    ("A) is about energy, so the correct answer is **B**.", "right"),
    ("B) is about contact.\n\nFinal answer: A", "wrong"),
    ("The answer is A. Wait, B) fits better. The answer is B.", "right"),
    ("A) or B)?\n\nConclusion:\n**B**", "right"),
    # not a clear final answer
    ("The answer is B. But A) could also be said.", "unclear"),
    ("B) fits, so the wrong answer is A", "unclear"), ("A) fits, and I do not think the answer is B", "unclear"),
    ("A) fits. The correct answer is not B.", "unclear"), ("A) or B)? The answer is either A) or B).", "unclear"),
    ("A) or B)? The answer is a matter of opinion.", "unclear"),
])
def test_a_clearly_stated_final_choice_decides(answer, result):
    assert check_choice(answer, "B", Q).result == result


@pytest.mark.parametrize("answer,result", [
    (r"\boxed{B}", "right"), (r"The answer is $\boxed{\text{B}}$.", "right"), (r"\boxed{\mathbf{A}}", "wrong"),
    (r"\boxed{A} or \boxed{B}", "unclear"), (r"It is not \boxed{B}", "unclear"), (r"\boxed{42}", "unclear"),
    # beyond the plan
    (r"\boxed{(B)}", "right"), (r"$$\boxed{ \textbf{(B)} }$$", "right"), (r"\boxed{B", "unclear"),
])
def test_boxed_choice(answer, result):
    assert check_choice(answer, "B", Q).result == result


@pytest.mark.parametrize("answer,result", [
    ("It is not from a known sender, so not Spam? It has a link.\n\n### Conclusion:\n**Spam**.", "right"),
    ("It looks like Spam at first.\n\nClassification: **Not Spam**", "wrong"),
    ("Spam or Not Spam? The answer is Spam or Not Spam", "unclear"),
    ("Not Spam at first. Conclusion: Spam? No.", "unclear"),
])
def test_a_clearly_stated_final_label_decides(answer, result):
    assert check_label(answer, "Spam", ["Spam", "Not Spam"]).result == result


def test_longer_option_wins_over_one_inside_it():
    question = "Pick:\nA. energy\nB. electrical energy"
    assert check_choice("It is electrical energy", "B", question).result == "right"


def test_label_prefers_longest():
    assert check_label("This is Not Spam.", "Spam", ["Spam", "Not Spam"]).result == "wrong"


def test_two_labels():
    assert check_label("Spam or Not Spam", "Spam", ["Spam", "Not Spam"]).result == "unclear"


@pytest.mark.parametrize("answer,result", [
    ("Spam: No", "unclear"), ("Spam? No.", "unclear"), ("Spam. No doubt about it", "unclear"), ("Spam: yes", "right"),
    ("It is Spam, nothing else", "unclear")])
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


# ── Found in review: realistic wording that used to get a confident wrong decision ──

HYPO = "Which of the following is not a symptom of hypothyroidism?\nA. Weight gain\nB. Tachycardia\nC. Fatigue\nD. Cold intolerance"


@pytest.mark.parametrize("answer", [
    "The answer is A or B.", "Answer: B/C", "A and B", "Option B is incorrect.", "B. is wrong.", "B) isn't right.",
    "Option A is incorrect because weight gain is a symptom. The fast heart rate is the one that does not fit.",
    "Think about it: weight gain is a common symptom of it. A fast heartbeat is the exception.",
    "Weight gain is a common symptom.", "We can rule out option D.", "I would eliminate D.", "It is unlikely to be option D.",
    "The one that does not fit is B.",  # probably B, but "not" is too close to be sure
])
def test_a_choice_that_is_only_mentioned_is_unclear(answer):
    for expected in "ABCD":
        assert check_choice(answer, expected, HYPO).result == "unclear"


@pytest.mark.parametrize("answer", [
    "Tachycardia", "It is not a slow pulse, so the answer is B.", "The answer is Tachycardia.",
    "The answer is B, because the pulse is not raised.", "B. Tachycardia", "The symptom that is out of place is tachycardia."])
def test_a_choice_that_is_made_is_still_read(answer):
    assert check_choice(answer, "B", HYPO).result == "right"


@pytest.mark.parametrize("answer", [
    "This message is unlikely to be spam.", "I would not say that this is spam.",
    "This message is legitimate and shows none of the signs of spam.", "It is a genuine message rather than spam.",
    "There is nothing here that suggests spam.", "It is hardly spam."])
def test_a_label_in_a_doubting_sentence_is_unclear(answer):
    for expected in ("Spam", "Not Spam"):
        assert check_label(answer, expected, ["Spam", "Not Spam"]).result == "unclear"


@pytest.mark.parametrize("answer", ["It is far from positive.", "Nothing positive here.", "There is nothing negative about it.", "Positive? Hardly."])
def test_a_sentiment_in_a_doubting_sentence_is_unclear(answer):
    assert check_label(answer, "Positive", ["Positive", "Negative"]).result == "unclear"


def test_a_reason_after_the_label_does_not_undo_it():
    assert check_label("Negative, because the reviewer did not enjoy it.", "Negative", ["Positive", "Negative"]).result == "right"


@pytest.mark.parametrize("answer,result", [
    ("No", "right"), ("**No**, they cannot.", "right"), ("No it is not.", "right"), ("The answer is no.", "right"), ("Yes, they can.", "wrong"),
    ("Yes penguins can.", "wrong"), ("Penguins cannot fly.\n\nNo.", "right"),
    ("There is no information about penguins.", "unclear"), ("No information is given.", "unclear"), ("Yes and no.", "unclear"),
    ("No. Well, yes.\nYes.", "unclear"), ("Penguins are birds.", "unclear"), ("", "wrong")])
def test_yes_or_no_must_be_the_answer_not_just_a_word(answer, result):
    assert check_answer("knowledge", answer, "no", "Can penguins fly?", []).result == result


@pytest.mark.parametrize("answer", [
    "The capital is Lyon, although many people think it is Paris.", "Paris is incorrect.", "Paris or Lyon", "Is it Paris? Hmm. It is Lyon.",
    "The document does not mention Paris.", "Many say Paris, but it is Lyon.", "It could be Lyon or Paris.", "Lyon rather than Paris."])
def test_a_fact_that_is_only_mentioned_is_unclear(answer):
    assert check_fact(answer, "Paris").result == "unclear"


def test_a_conversion_is_not_a_second_guess():
    # A real answer to a default question.
    answer = "The boiling point of water at sea level is **100 degrees Celsius** or **212 degrees Fahrenheit**."
    assert check_fact(answer, "100 degrees Celsius").result == "right"
    assert check_fact("It ended in 1945 or 1946.", "1945").result == "unclear"


@pytest.mark.parametrize("answer,result", [
    ("Tom was open because he threw the ball to Jim.", "unclear"), ("Jim threw it to Tom.", "unclear"),
    ("Jim", "right"), ("Jim was open.", "right")])
def test_naming_both_alternatives_is_unclear(answer, result):
    question = "Sentence: Tom threw the ball to Jim because he was open.\nQuestion: Who was open, Tom or Jim?\nAnswer with one name only."
    assert check_answer("qa", answer, "Jim", question, []).result == result


# ── Numbers a person would read differently: unclear, not wrong and not right ──

WORKING = " Here is the working." + " First add the prices, then take off the discount, then check the total again." * 5 + " That was 3 shirts and 2 pairs of pants."


@pytest.mark.parametrize("answer,expected", [
    # right, but written in another way
    ("It will take John 3 hours and 30 minutes.", "3.5"), ("3 hours 30 min", "3.5"), ("It takes 1 hour and 15 minutes.", "75"),
    ("Three and a half hours.", "3.5"), ("It takes 3 and a half hours", "3.5"), ("There are seven apples.", "7"),
    ("She has twenty-one left.", "21"), ("He sold two hundred and five clips.", "205"), ("She pays 85 dollars and 50 cents.", "85.5"),
    # right, then explained at length
    ("Sam spends $85.50." + WORKING, "85.5"), ("**Answer: 85.5**\n" + WORKING, "85.5"), ("Let me see. The answer is 85.5." + WORKING, "85.5"),
    # the expected number, but turned down
    ("The answer is not 18", "18"), ("9*2=18? No, that is wrong.", "18"), ("It cannot be 18.", "18"), ("18 is incorrect.", "18"),
])
def test_a_number_that_needs_a_person_is_unclear(answer, expected):
    assert check_number(answer, expected).result == "unclear"


@pytest.mark.parametrize("answer,expected,result", [
    ("It will take 4 hours and 30 minutes.", "3.5", "wrong"), ("There are eight apples.", "7", "wrong"), ("I have no idea.", "7", "wrong"),
    ("Sam spends $80." + WORKING, "85.5", "wrong"), ("One of them is wrong. So 12.", "5", "wrong"),
    ("It is not 17, so the answer is 18.", "18", "right"), ("No discount applies. She pays $18.", "18", "right"),
    ("Seven plus one is 8", "8", "right"),
])
def test_other_numbers_are_still_decided(answer, expected, result):
    assert check_number(answer, expected).result == result


# ── Text no person would write ────────────────────────────

@pytest.mark.parametrize("text", [
    "hundred " * 200, "9" * 400 + " and a half", "9" * 5000 + " hours 5 minutes", "5 hours " + "9" * 5000 + " minutes",
    "9" * 5000 + " dollars and 5 cents", "million " * 200, "9" * 400 + "/" + "9" * 400, "9" * 400 + " 1/2", "1/0", "hundred " * 200 + "and a half"])
def test_an_amount_too_large_to_read_is_no_match(text):
    assert check_number(text, "7").result == "wrong"
    assert check_number(text + ". The answer is 7", "7").result == "right"


HARD_TO_READ = {
    "digits": "9" * 30_000, "digits then a word": "9" * 30_000 + " apples", "digits with commas": "123,456," * 4_000,
    "digits with points": "1.2." * 8_000, "spaces after a digit": "5" + " " * 30_000 + "x", "number words": "hundred " * 4_000,
    "teens": "sixteen " * 4_000 + "sixteenx", "spaces in a fraction": "\\frac{" + " " * 30_000, "open fractions": "\\frac{1}" * 4_000,
    "hours": "5 hours " * 4_000, "minuses": "-" * 30_000, "answers": "answer " * 4_000, "line ends": "\n" * 30_000 + "x"}


@pytest.mark.parametrize("kind", HARD_TO_READ)
def test_reading_a_number_stays_fast(kind):
    """It runs between two questions, on the loop that also serves the pages."""
    started = time.perf_counter()
    check_number(HARD_TO_READ[kind], "5")
    assert time.perf_counter() - started < 1


# ── Answers that were once decided wrongly ────────────────────────

@pytest.mark.parametrize("answer,expected", [
    ("Sydney is the capital of Australia. It is larger than Canberra.", "Canberra"),
    ("Mars is the largest planet, larger than Jupiter.", "Jupiter"),
    ("The warranty is 3 years. It was 2 years before.", "2 years"),
])
def test_an_expected_answer_that_is_only_compared_with_is_unclear(answer, expected):
    assert check_fact(answer, expected).result == "unclear"


@pytest.mark.parametrize("answer,expected", [
    ("The capital is Canberra. Sydney is larger than Canberra.", "Canberra"),
    ("James Buchanan was president before Lincoln.", "James Buchanan"),
    ("Canberra is smaller than Sydney.", "Canberra"),
])
def test_a_clear_claim_stays_right_beside_a_comparison(answer, expected):
    assert check_fact(answer, expected).result == "right"


@pytest.mark.parametrize("answer,result", [
    ("**Answer: 20** (that is 2 + 18)", "unclear"), ("The final answer is 20, which is 2 more than 18.", "unclear"),
    ("The answer is 3 * 6 = 18", "right"), ("The answer is $18.", "right"), ("Answer: **18**", "right"), ("Answer: 12 + 6 = **18**", "right"),
])
def test_a_stated_final_number_that_differs_is_unclear(answer, result):
    assert check_number(answer, "18").result == result


@pytest.mark.parametrize("answer,expected", [
    ("The company earned 2 million dollars.", "2000000"), ("It is 1.5 million.", "1500000"), ("She paid $5k.", "5000"),
    ("The total is 1 000 000.", "1000000"), ("The chance is 50%.", "0.5"), ("It is \u00bd.", "0.5"), ("It takes 2\u00bd hours.", "2.5"),
])
def test_an_amount_written_another_way_is_unclear_not_wrong(answer, expected):
    assert check_number(answer, expected).result == "unclear"


def test_long_texts_do_not_hold_up_the_app():
    began = time.perf_counter()
    check_fact("A or B.", "Tom", "who was it " + "tom or jim " * 2000)
    check_fact("w" * 20_000, "Tom", "w" * 20_000)
    check_choice("A or B, " * 2500, "B", "Q?\nA. one\nB. two")
    check_number("1 000 " * 5000 + "5" * 5000 + "%", "7")
    assert time.perf_counter() - began < 1.5

