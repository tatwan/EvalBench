"""
Run model-written code, only ever inside a sandbox.

macOS: the built-in sandbox. Elsewhere: Docker, with an image already on the
machine. With neither, nothing runs and the reason is "no_sandbox".

Apple marks sandbox-exec as deprecated, so everything about it stays in this file.
"""
import ast
import ctypes
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import warnings
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Literal


@dataclass(frozen=True)
class CodeRun:
    passed: bool
    reason: Literal["passed", "failed", "time", "memory", "blocked", "no_sandbox"]
    detail: str = ""


_SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_POLL_S = 0.03
_START_S = {"macos": 10.0, "docker": 30.0}

# Later rules win. Signals are denied because code could otherwise kill any of
# your programs, including this one. Other programs and system services are denied
# because one of them (`open`, launchd) could start something outside the sandbox.
_PROFILE = """(version 1)
(allow default)
(deny network*)
(deny file-write*)
(allow file-write-data (literal "/dev/null"))
(deny file-read* (subpath (param "HOME")))
(allow file-read* (subpath (param "PYTHON")) (subpath (param "WORK")))
(allow file-read-metadata)
(deny process-fork)
(deny signal)
(allow signal (target self))
(deny appleevent-send)
(deny process-exec*)
(allow process-exec* (subpath (param "PYTHON")))
(deny mach-lookup)
(deny mach-register)
(deny job-creation)
(deny lsopen)
"""

# Runs in the child with the plain interpreter. It must import nothing from the
# app: that import is what used to make every check time out.
# Input: 8-digit length, JSON {blocks, tests}, then a token. The token is read only
# after the tests pass, and results go out on a private copy of stdout, so
# printing "PASS" or exiting early does not count as passing.
_RUNNER = r'''
import __future__, ast, errno, json, os, resource, socket, sys, types

FUTURE = 0
for name in __future__.all_feature_names:
    FUTURE |= getattr(__future__, name).compiler_flag

def main():
    read, write, dumps = os.read, os.write, json.dumps
    source, out = os.dup(0), os.dup(1)
    null = os.open("/dev/null", os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)

    def take(size):
        data = b""
        while len(data) < size:
            part = read(source, size - len(data))
            if not part:
                break
            data += part
        return data

    def parse(blocks):
        """The blocks as one program or, if a loose snippet breaks it, those that parse alone."""
        try:
            return [ast.parse("\n".join(blocks), "answer")]
        except SyntaxError:
            alone = []
            for block in blocks:
                try:
                    alone.append(ast.parse(block, "answer"))
                except SyntaxError:
                    pass
            if not alone:
                raise
            return alone

    def run_answer(blocks, space):
        """
        Statement by statement, so that a usage example that fails does not hide a
        working function: the tests decide. Trying something forbidden still ends it.
        """
        for tree in parse(blocks):
            flags = compile(tree, "answer", "exec").co_flags & FUTURE
            for statement in tree.body:
                code = compile(ast.Module([statement], []), "answer", "exec", flags, True)
                try:
                    exec(code, space)
                except BaseException as error:
                    if why(error) != "failed":
                        raise

    def why(error):
        if isinstance(error, (PermissionError, ConnectionError, socket.gaierror)) or (
                isinstance(error, OSError) and error.errno in (errno.EROFS, errno.ENETUNREACH, errno.ENETDOWN)):
            return "blocked"
        return "memory" if isinstance(error, MemoryError) else "failed"

    job = json.loads(take(int(take(8))))
    resource.setrlimit(resource.RLIMIT_CPU, (job["cpu"], job["cpu"]))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    module = types.ModuleType("solution")
    sys.modules["solution"] = module
    write(out, b"ready\n")
    try:
        run_answer(job["blocks"], module.__dict__)
        exec(compile(job["tests"], "tests", "exec"), module.__dict__)
        result = {"token": take(32).decode()}
    except BaseException as error:
        result = {"reason": why(error), "detail": (type(error).__name__ + ": " + str(error))[:500]}
    write(out, dumps(result).encode() + b"\n")
    os._exit(0)

main()
'''


# ── Which sandbox ─────────────────────────────────────────

@lru_cache(maxsize=1)
def _macos_works() -> bool:
    if sys.platform != "darwin" or not os.path.exists(_SANDBOX_EXEC):
        return False
    try:
        probe = subprocess.run(
            [_SANDBOX_EXEC, "-p", "(version 1)(allow default)", "/usr/bin/true"],
            capture_output=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return probe.returncode == 0


@lru_cache(maxsize=1)
def _docker_image() -> str | None:
    """An official Python image already on this machine. Never downloads one."""
    try:
        listed = subprocess.run(
            ["docker", "images", "--format", "{{.Repository}}:{{.Tag}}"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    images = [i for i in listed.stdout.split() if re.fullmatch(r"python:3[\w.\-]*", i)]
    return max(images, default=None)


def available() -> str | None:
    if _macos_works():
        return "macos"
    return "docker" if _docker_image() else None


# ── The code itself ───────────────────────────────────────

_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[ \t]*([\w+#.\-]*)[^\n]*\n(.*?)(?:^[ \t]*\1[^\n]*$|\Z)", re.M | re.S)
_TAGS = re.compile(r"\[PYTHON\]\s*\n(.*?)(?:\[/PYTHON\]|\Z)", re.S)


def _parse(code: str) -> ast.Module | SyntaxError | None:
    """The code as a tree, or what is wrong with it. Parsing runs nothing."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(code)
    except SyntaxError as error:
        return error
    except (ValueError, RecursionError, MemoryError):
        return None


def _code_in(text: str) -> str:
    """
    The code in an answer that marks none: the longest run of lines that is Python
    and defines or imports something. The text itself if it is all code, or has none.
    """
    if isinstance(_parse(text), ast.Module):
        return text
    lines, best = text.split("\n"), []
    for start, first in enumerate(lines):
        if len(lines) - start <= len(best):
            break
        if not first.strip():
            continue
        # A run may be indented as a whole, as Markdown code is. It ends where that indent does.
        indent = first[:len(first) - len(first.lstrip())]
        run = []
        for line in lines[start:]:
            if line.strip() and not line.startswith(indent):
                break
            run.append(line[len(indent):])
        while len(run) > len(best):
            found = _parse("\n".join(run))
            if isinstance(found, ast.Module):
                if any(isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom)) for s in found.body):
                    best = run
                break
            # Every shorter run that still has the bad line is bad too.
            bad = found.lineno if found and found.lineno else len(run)
            run = run[:min(bad, len(run)) - 1]
    return "\n".join(best).strip("\n") or text


def _blocks(text: str) -> list[str]:
    """
    The Python in an answer, block by block. Blocks marked as Python win over
    unmarked ones, which are often sample output. No blocks: the code in the text.
    """
    fenced = [(lang.lower(), body) for _, lang, body in _FENCE.findall(text)] or [("python", b) for b in _TAGS.findall(text)]
    if not fenced:
        return [_code_in(text)]
    python = [body for lang, body in fenced if lang in ("python", "py", "python3")]
    unmarked = [body for lang, body in fenced if not lang]
    return [textwrap.dedent(body).strip("\n") for body in python or unmarked or [body for _, body in fenced]]


def strip_fences(text: str) -> str:
    return "\n".join(_blocks(text))


# ── Running it ────────────────────────────────────────────

def _command(kind: str, work: Path, memory_mb: int) -> list[str]:
    if kind == "macos":
        runner = work / "runner.py"
        runner.write_text(_RUNNER)
        python = os.path.realpath(getattr(sys, "_base_executable", None) or sys.executable)
        return [
            _SANDBOX_EXEC,
            "-D", f"HOME={Path.home().resolve()}",
            "-D", f"PYTHON={Path(sys.base_prefix).resolve()}",
            "-D", f"WORK={work}",
            "-p", _PROFILE,
            python, "-I", "-X", "utf8", str(runner),
        ]
    return [
        "docker", "run", "--rm", "-i", "--pull", "never", "--name", work.name,
        "--network", "none", "--read-only", "--memory", f"{memory_mb}m", "--memory-swap", f"{memory_mb}m",
        "--pids-limit", "32", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", "65534:65534", _docker_image() or "", "python", "-I", "-X", "utf8", "-c", _RUNNER,
    ]


# macOS ignores memory limits, so the parent has to watch. The resident size alone
# misses memory that macOS has compressed; the footprint counts it.

def _resident_mb(pid: int) -> float:
    seen = subprocess.run(["/bin/ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True)
    return int(seen.stdout.strip() or 0) / 1024


@lru_cache(maxsize=1)
def _libproc() -> ctypes.CDLL | None:
    try:
        library = ctypes.CDLL("/usr/lib/libproc.dylib")
        library.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        return library
    except (OSError, AttributeError):
        return None


def _usage(pid: int) -> tuple[float, bool] | None:
    """The highest footprint so far in MB, and whether the program has ended. Works until its end is collected."""
    library = _libproc()
    if library is None:
        return None
    # struct rusage_info_v4 in <sys/resource.h>: a 16-byte id, then 35 numbers.
    numbers = (ctypes.c_uint64 * 37)()
    if library.proc_pid_rusage(pid, 4, numbers) != 0:
        return None
    footprint, ended_at, highest = numbers[2 + 7], numbers[2 + 9], numbers[2 + 28]
    return max(footprint, highest) / (1 << 20), ended_at != 0


def run_code(answer: str, tests: str, time_s: float = 5.0, memory_mb: int = 256) -> CodeRun:
    kind = available()
    if kind is None:
        return CodeRun(False, "no_sandbox", "No sandbox is available, so the code was not run.")

    token = secrets.token_hex(16)
    job = json.dumps({"blocks": _blocks(answer), "tests": tests, "cpu": int(time_s) + 2}).encode()
    message = b"%08d" % len(job) + job + token.encode()

    with tempfile.TemporaryDirectory(prefix="evalbench-sandbox-") as folder:
        work = Path(folder).resolve()
        proc = subprocess.Popen(
            _command(kind, work, memory_mb), cwd=work, env={"PATH": os.environ.get("PATH", "")} if kind == "docker" else {},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        )
        output = bytearray()
        threads = [
            threading.Thread(target=_send, args=(proc, message), daemon=True),
            threading.Thread(target=_receive, args=(proc, output), daemon=True),
        ]
        for thread in threads:
            thread.start()
        try:
            stopped = _watch(kind, proc, output, time_s, memory_mb)
        finally:
            _stop(kind, proc, work.name)
            for thread in threads:
                thread.join(2)
            errors = proc.stderr.read(2000).decode(errors="replace").strip() if proc.stderr else ""
            for pipe in (proc.stdout, proc.stderr):
                if pipe:
                    pipe.close()

    if stopped:
        return stopped
    ready, _, rest = bytes(output).partition(b"\n")
    if ready != b"ready":
        return CodeRun(False, "no_sandbox", f"The sandbox did not start. {errors}".strip())
    try:
        result = json.loads(rest)
    except ValueError:
        if kind == "docker" and proc.returncode == 137:
            return CodeRun(False, "memory", f"It used more than {memory_mb} MB.")
        return CodeRun(False, "failed", "It stopped before the tests finished.")
    if result.get("token") == token:
        return CodeRun(True, "passed")
    reason = result.get("reason")
    if reason not in ("failed", "blocked", "memory"):
        reason = "failed"
    return CodeRun(False, reason, str(result.get("detail", "")))


def _watch(kind: str, proc: subprocess.Popen, output: bytearray, time_s: float, memory_mb: int) -> CodeRun | None:
    """Wait for the child to end. Returns a result only if it had to be stopped."""
    deadline, ready = time.monotonic() + _START_S[kind], False
    while True:
        # Read the memory before collecting the end, or a short peak would go unseen.
        usage = _usage(proc.pid) if kind == "macos" else None
        ended = usage[1] if usage else proc.poll() is not None
        if kind == "macos" and max(usage[0] if usage else 0, 0 if ended else _resident_mb(proc.pid)) > memory_mb:
            return CodeRun(False, "memory", f"It used more than {memory_mb} MB.")
        if ended:
            proc.wait()
            return None
        if not ready and b"\n" in output:
            ready, deadline = True, time.monotonic() + time_s
        if time.monotonic() > deadline:
            if not ready:
                return CodeRun(False, "no_sandbox", "The sandbox took too long to start.")
            return CodeRun(False, "time", f"It was still running after {time_s:g} seconds.")
        time.sleep(_POLL_S)


def _stop(kind: str, proc: subprocess.Popen, name: str) -> None:
    if proc.poll() is None:
        if kind == "docker":
            subprocess.run(["docker", "kill", name], capture_output=True, timeout=20)
        proc.kill()
    proc.wait()


def _send(proc: subprocess.Popen, message: bytes) -> None:
    try:
        with proc.stdin as pipe:
            pipe.write(message)
    except OSError:
        pass  # the child ended first; its output says why


def _receive(proc: subprocess.Popen, output: bytearray) -> None:
    while len(output) < 65536:
        part = os.read(proc.stdout.fileno(), 4096)
        if not part:
            return
        output += part
