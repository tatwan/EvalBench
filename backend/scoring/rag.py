"""
RAG evaluation: is the answer faithful to the document the model was given?
Whether the answer is right is checked separately, by rule.
"""
from typing import Any

from backend.scoring.llm_judge import JudgeScore, ask_judge

FAITHFULNESS_PROMPT = """You are evaluating whether an answer is faithful to a provided context (i.e., does not state facts beyond what the context contains).

Context: {context}
Answer: {answer}

Score the faithfulness from 1 to 5:
1 = Answer contradicts or completely ignores the context
2 = Answer mostly ignores the context
3 = Answer is partially grounded in the context
4 = Answer is mostly grounded in the context
5 = Answer is fully grounded in the context with no unsupported claims

Provide a short justification, then a score from 1 to 5.
Format:
Justification: <short rationale>
Score: <int>"""


def judge_faithfulness(context: str, answer: str, client: Any, anthropic_client: Any, model: str) -> JudgeScore:
    if not client and not anthropic_client:
        return JudgeScore(None, "Judge model not configured in Settings.")
    return ask_judge(client, anthropic_client, model, FAITHFULNESS_PROMPT.format(context=context, answer=answer))
