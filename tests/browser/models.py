"""The invented models of the browser tests, and what each one gets right."""

# name: (family, size in GB, tokens per second, the ten math questions: 1 right, 0 wrong)
MATH = {
    "llama3.2:3b": ("llama", 2.02, 97.5, "1111110111"),
    "mistral-nemo:latest": ("llama", 7.07, 44.0, "1111101111"),
    "codellama:7b": ("llama", 3.83, 62.0, "0101011010"),
    "smollm2:360m": ("llama", 0.73, 201.0, "0001010010"),
    "deepseek-coder:1.3b": ("llama", 0.78, 152.0, "0001010000"),
    "functiongemma:latest": ("gemma3", 0.3, 178.0, "0001000000"),
}
CLOUD = ("gpt-5.4-nano", 43.0, "1111111111")
EMBEDDER = ("all-minilm:latest", "bert", 0.05)
LONG_NAME = "an-organisation-with-a-long-name/a-model-with-an-even-longer-name-instruct-q4_K_M:release-candidate"

WRONG_NUMBERS = (96, 12, 15, 3000, 4, 660, 10000, 44, 1200, 95)


def answer(expected: str, index: int, how: str) -> str:
    """What a model says when it is right (1), wrong (0) or unclear (u)."""
    if how == "1":
        return f"I went through it one step at a time.\n\nThe answer is {expected}."
    if how == "u":
        return f"It is probably {expected}, and I started from 7."
    return f"I put the numbers together.\n\nThe answer is {WRONG_NUMBERS[index % 10]}."
