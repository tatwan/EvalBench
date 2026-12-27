"""pass@k for model-written code. The code itself runs in code_sandbox."""
from typing import List, Tuple

from backend.scoring.code_sandbox import run_code


def pass_at_1(code: str, tests: str, timeout_s: float = 5.0) -> Tuple[float, str]:
    """Runs code + tests in the sandbox. Returns: (score, message)"""
    run = run_code(code, tests, time_s=timeout_s)
    return (1.0, "passed") if run.passed else (0.0, run.detail or run.reason)


def evaluate_attempts(codes: List[str], tests: str, timeout_s: float = 5.0) -> List[Tuple[float, str]]:
    return [pass_at_1(code, tests, timeout_s) for code in codes]


def pass_at_k(codes: List[str], tests: str, k: int, timeout_s: float = 5.0) -> Tuple[float, List[Tuple[float, str]]]:
    attempts = evaluate_attempts(codes[: max(1, k)], tests, timeout_s)
    passed = any(score >= 1.0 for score, _ in attempts)
    return (1.0 if passed else 0.0), attempts
