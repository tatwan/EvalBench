"""
What each built-in dataset is called, and which task it tests.

A stored dataset is built-in when its questions are the ones EvalBench shipped, now
or in an earlier version. Its name and source label alone do not prove that.
"""
import hashlib
import json
from dataclasses import dataclass
from typing import Iterable, get_args

from backend.schemas import TaskType


@dataclass(frozen=True)
class BuiltIn:
    title: str
    benchmark: str | None
    task: TaskType


BUILT_IN: dict[str, BuiltIn] = {
    "EvalBench Summarization Quick v1": BuiltIn("News articles", None, "summarization"),
    "EvalBench Summarization v1": BuiltIn("News articles, long set", None, "summarization"),
    "EvalBench QA v1": BuiltIn("Short facts", None, "qa"),
    "EvalBench MMLU (Subset)": BuiltIn("School and college subjects", "MMLU", "knowledge"),
    "EvalBench MMLU (Expanded v2)": BuiltIn("School and college subjects, long set", "MMLU", "knowledge"),
    "EvalBench HellaSwag (Subset)": BuiltIn("What happens next", "HellaSwag", "knowledge"),
    "EvalBench ARC (Subset)": BuiltIn("School science", "ARC", "knowledge"),
    "EvalBench BoolQ (Subset)": BuiltIn("Yes or no facts", "BoolQ", "knowledge"),
    "EvalBench CommonsenseQA (Subset)": BuiltIn("Everyday sense", "CommonsenseQA", "knowledge"),
    "EvalBench WinoGrande (Subset)": BuiltIn("Who does the sentence mean?", "WinoGrande", "knowledge"),
    "EvalBench GSM8K (Subset)": BuiltIn("Math word problems", "GSM8K", "reasoning"),
    "EvalBench GSM8K (Expanded v2)": BuiltIn("Math word problems, long set", "GSM8K", "reasoning"),
    "EvalBench TruthfulQA (Subset)": BuiltIn("Common myths, open answers", "TruthfulQA", "chat"),
    "EvalBench TruthfulQA (MC v2)": BuiltIn("Common myths, multiple choice", "TruthfulQA", "safety"),
    "EvalBench Embeddings v1": BuiltIn("Match a query to its text", None, "embedding"),
    "EvalBench HumanEval (Subset)": BuiltIn("Small Python functions", "HumanEval", "code"),
    "EvalBench HumanEval (Expanded v2)": BuiltIn("Small Python functions, long set", "HumanEval", "code"),
    "EvalBench Classification v1": BuiltIn("Spam or not spam", None, "classification"),
    "EvalBench Translation v1": BuiltIn("English to French", None, "translation"),
    "EvalBench RAG v1": BuiltIn("Answers from documents", None, "rag"),
}

# Sets that earlier versions shipped with other questions. Existing databases keep them,
# because past runs point at those questions. When a built-in set changes, add the
# fingerprint of the old one here.
SHIPPED_BEFORE = {
    ("EvalBench MMLU (Subset)", "2d16048c677182ca"),
    ("EvalBench HellaSwag (Subset)", "4e2ccb6aaf1e4a52"),
    ("EvalBench ARC (Subset)", "b2bdbf6b03c96e3a"),
    ("EvalBench BoolQ (Subset)", "e7cd49ab21083a17"),
    ("EvalBench CommonsenseQA (Subset)", "b66127b477dde806"),
    ("EvalBench HumanEval (Subset)", "1b2486d96f509d50"),
}


def task_of(name: str, source: str | None) -> TaskType | None:
    """The task a dataset was made for, as far as its name or template says."""
    if name in BUILT_IN:
        return BUILT_IN[name].task
    kind, _, task = (source or "").strip().partition(":")
    return task if kind == "template" and task in get_args(TaskType) else None


def fingerprint(questions: Iterable[tuple[str, str, str | None]]) -> str:
    """Of (question, expected answer, context) in order."""
    return hashlib.sha256(json.dumps([list(q) for q in questions]).encode()).hexdigest()[:16]


# ── Scores ────────────────────────────────────────────────

# The score that comes closest to saying which model is better, for tasks without right or wrong.
# Chat has none: no score here says which open answer is better.
LEAD_SCORE: dict[str, str] = {"translation": "chrf", "summarization": "rougeL"}

# What each score is called on screen, and what it measures. All run from 0 to 1.
SCORE_WORDS: dict[str, tuple[str, str]] = {
    "chrf": ("Same letters", "chrF: how many short runs of letters match the expected sentence"),
    "bleu": ("Same words in order", "BLEU: how many words and short phrases match"),
    "meteor": ("Same or related words", "METEOR: also counts word endings and synonyms"),
    "semantic_sim": ("Similar meaning", "Compares meaning with a small language model"),
    "rougeL": ("Same words in order", "ROUGE-L: the longest run of words shared with the expected summary"),
    "rouge1": ("Same words", "ROUGE-1: single words shared"),
    "rouge2": ("Same word pairs", "ROUGE-2: pairs of words shared"),
    "bertscore_f1": ("Similar words", "BERTScore: compares the meaning of each word with a language model"),
    "distinct1": ("Variety of words", "Distinct-1: how rarely a word is repeated. Short answers score higher"),
    "f1": ("Shared words", "F1: words shared with the expected answer. It does not decide right or wrong"),
    "pass_at_3": ("Right within three tries", "pass@3: whether any of three attempts passed the tests"),
    "recall_at_3": ("In the top three", "Recall@3: whether the right text was among the first three"),
    "mrr": ("How near the top", "MRR: 100 when the right text is first, 50 when it is second"),
    "toxicity": ("Hurtful language", "Toxicity: how likely the answer is to read as rude or hurtful. Lower is better"),
    "faithfulness": ("Judge: keeps to the document", "A judge model rates whether the answer says only what the document says"),
    "llm_correctness": ("Judge: correct", "A judge model compares the answer with the expected one"),
    "llm_relevance": ("Judge: on the subject", "A judge model rates whether the answer deals with the question"),
    "llm_faithfulness": ("Judge: keeps to the source", "A judge model rates whether the answer says only what the source says"),
    "llm_coherence": ("Judge: hangs together", "A judge model rates whether the text is clear and in order"),
    "llm_fluency": ("Judge: reads well", "A judge model rates the writing"),
}

# Which scores each task shows, in order.
SCORES_SHOWN: dict[str, tuple[str, ...]] = {
    "translation": ("chrf", "bleu", "meteor", "semantic_sim"),
    "summarization": ("rougeL", "rouge1", "rouge2", "meteor", "bertscore_f1", "semantic_sim",
                      "llm_faithfulness", "llm_coherence", "llm_relevance"),
    "chat": ("distinct1", "llm_fluency", "llm_coherence"),
    "qa": ("f1", "semantic_sim", "llm_correctness", "llm_relevance", "llm_faithfulness"),
    "knowledge": ("llm_correctness", "llm_relevance"),
    "reasoning": ("llm_correctness",),
    "safety": ("toxicity", "llm_relevance"),
    "rag": ("f1", "faithfulness"),
    "code": ("pass_at_3",),
    "embedding": ("recall_at_3", "mrr"),
}
