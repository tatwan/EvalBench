"""
A stand-in for Ollama. It answers from a table, and a test can make it slow, broken or silent:

    POST /control {"off": true, "delay": 0.2, "failing": ["codellama:7b"], "installed": [...], "answers": {model: {question: text}}}
    POST /control {"allow": 0} makes every question wait; {"more": 2} lets two through. The tests of a run that is going use this.
    POST /control {"reset": true}
"""
import hashlib
import json
import math
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from backend.services.dataset_seeder import SEEDS
from tests.browser.models import EMBEDDER, MATH, answer

QUESTIONS = {
    item["input"]: (index, item["expected_output"])
    for _, items in SEEDS.values() for index, item in enumerate(items)}


def fresh() -> dict:
    return {"off": False, "delay": 0.0, "failing": [], "installed": [*MATH, EMBEDDER[0]], "answers": {}, "allow": None}


state = fresh()
changed = threading.Condition()


def wait_for_leave() -> None:
    with changed:
        changed.wait_for(lambda: state["allow"] is None or state["allow"] > 0)
        if state["allow"] is not None:
            state["allow"] -= 1


def tag(name: str) -> dict:
    family, size = MATH[name][:2] if name in MATH else EMBEDDER[1:] if name == EMBEDDER[0] else ("llama", 1.0)
    return {
        "name": name, "model": name, "size": int(size * 1e9), "digest": hashlib.sha256(name.encode()).hexdigest(),
        "details": {"family": family, "parameter_size": "1B", "quantization_level": "Q4_K_M", "context_length": 32768},
        "capabilities": ["embedding"] if family == "bert" else ["completion"],
    }


def reply(model: str, prompt: str) -> str:
    for question, text in state["answers"].get(model, {}).items():
        if question in prompt:
            return text
    found = next((QUESTIONS[q] for q in QUESTIONS if q in prompt), None)
    if not found:
        return "I am not sure."
    index, expected = found
    row = MATH[model][3] if model in MATH else "1"
    return answer(expected, index, row[index % len(row)])


def vector(text: str) -> list[float]:
    """Texts that share words point the same way."""
    out = [0.0] * 64
    for word in re.findall(r"[a-z]{4,}", text.lower()):
        out[int(hashlib.sha256(word.encode()).hexdigest(), 16) % 64] += 1.0
    length = math.sqrt(sum(x * x for x in out)) or 1.0
    return [x / length for x in out]


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def send(self, body: dict, status: int = 200) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if state["off"]:
            self.close_connection = True  # hangs up without a word
        elif self.path == "/api/tags":
            self.send({"models": [tag(name) for name in state["installed"]]})
        else:
            self.send({"error": "not found"}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
        if self.path == "/control":
            with changed:
                more = body.pop("more", 0)
                state.update({**(fresh() if body.pop("reset", False) else {}), **body})
                if state["allow"] is not None:
                    state["allow"] += more
                changed.notify_all()
            return self.send({"ok": True})
        if state["off"]:
            self.close_connection = True
            return None
        model = body.get("model", "")
        wait_for_leave()
        time.sleep(state["delay"])
        if model in state["failing"] or model not in state["installed"]:
            return self.send({"error": f"model '{model}' not found"}, 404)
        if self.path == "/api/embed":
            return self.send({"embeddings": [vector(t) for t in body["input"]], "total_duration": 10_000_000, "load_duration": 0})
        prompt = body.get("prompt") or body["messages"][-1]["content"]
        text = reply(model, prompt)
        speed = MATH[model][2] if model in MATH else 50.0
        return self.send({
            "model": model, "message": {"role": "assistant", "content": text}, "response": text, "done": True, "done_reason": "stop",
            "prompt_eval_count": 20, "eval_count": 40, "eval_duration": int(40 / speed * 1e9), "total_duration": 10_000_000,
            "load_duration": 0})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
