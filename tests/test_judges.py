from types import SimpleNamespace

import pytest

from backend.scoring import llm_judge, rag
from backend.scoring.llm_judge import evaluate_with_llm


class FakeJudge:
    """An OpenAI-style client that keeps what it was sent."""

    def __init__(self, reply="Justification: fine\nScore: 5"):
        self.reply, self.prompts = reply, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **sent):
        self.prompts.append(sent["messages"][-1]["content"])
        if isinstance(self.reply, Exception):
            raise self.reply
        message = SimpleNamespace(content=self.reply)
        return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason="stop")])


@pytest.fixture()
def judge(monkeypatch):
    def install(reply="Justification: fine\nScore: 5"):
        fake = FakeJudge(reply)
        monkeypatch.setattr(llm_judge, "get_judge_client", lambda db: (fake, "judge", None, None))
        return fake
    return install


def test_correctness_judge_sees_expected_answer(judge):
    fake = judge()
    assert evaluate_with_llm(None, "llm_correctness", "2+2?", "5", expected_text="FOUR-EXPECTED").score == 1.0
    assert "Expected Answer: FOUR-EXPECTED" in fake.prompts[0] and "Model Output: 5" in fake.prompts[0]


def test_faithfulness_judge_sees_the_source(judge):
    fake = judge()
    evaluate_with_llm(None, "llm_faithfulness", "Summarise", "Short", context_text="THE ARTICLE")
    assert "Context: THE ARTICLE" in fake.prompts[0]


@pytest.mark.parametrize("metric,missing", [("llm_correctness", "expected answer"), ("llm_faithfulness", "source")])
def test_a_judge_without_its_material_is_not_asked(judge, metric, missing):
    fake = judge()
    judged = evaluate_with_llm(None, metric, "Q", "A")
    assert judged.score is None and missing in judged.rationale and fake.prompts == []


def test_judge_error_is_not_zero(judge):
    judge(RuntimeError("server down"))
    judged = evaluate_with_llm(None, "llm_relevance", "Q", "A")
    assert judged.score is None and "server down" in judged.rationale


@pytest.mark.parametrize("reply", ["I like it.", "", "Score: excellent", "Score: 9", "Score: 0", "7"])
def test_unreadable_judge_reply_is_not_three(judge, reply):
    fake = judge(reply)
    assert evaluate_with_llm(None, "llm_relevance", "Q", "A").score is None
    assert rag.judge_faithfulness("doc", "answer", fake, None, "judge").score is None


@pytest.mark.parametrize("reply,score", [
    ("Justification: ok\nScore: 1", 0.0), ("Score: 3", 0.5), ("**Score:** 4", 0.75), ("score: 4/5", 0.75),
    ("Score (1-5): 2", 0.25), ("Good.\n5", 1.0), ("Score: 2 at first, but\nScore: 5", 1.0), ("Score: 4.0", 0.75)])
def test_readable_replies(judge, reply, score):
    fake = judge(reply)
    assert evaluate_with_llm(None, "llm_relevance", "Q", "A").score == score
    assert rag.judge_faithfulness("doc", "answer", fake, None, "judge").score == score


def test_rag_judge_sees_the_document_and_the_answer():
    fake = FakeJudge()
    rag.judge_faithfulness("THE DOCUMENT", "THE ANSWER", fake, None, "judge")
    assert len(fake.prompts) == 1
    assert "THE DOCUMENT" in fake.prompts[0] and "THE ANSWER" in fake.prompts[0]


def test_rag_judge_error_and_missing_judge_are_not_zero():
    assert rag.judge_faithfulness("doc", "a", FakeJudge(RuntimeError("no")), None, "judge").score is None
    assert rag.judge_faithfulness("doc", "a", None, None, "").score is None
