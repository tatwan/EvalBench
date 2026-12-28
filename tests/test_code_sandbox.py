import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from backend.scoring import code_exec, code_sandbox
from backend.scoring.code_sandbox import run_code, strip_fences

needs_sandbox = pytest.mark.skipif(
    code_sandbox.available() is None,
    reason="no macOS sandbox and no Docker with a local Python image, so model code may not run here",
)

GOOD = "def add(a,b):\n    return a+b"
T = "assert add(1,2)==3"


@needs_sandbox
def test_good():
    assert run_code(GOOD, T).passed


@needs_sandbox
def test_fenced():
    assert run_code(f"Sure:\n```python\n{GOOD}\n```\nDone.", T).passed


@needs_sandbox
def test_wrong():
    assert run_code("def add(a,b): return a-b", T).reason == "failed"


@needs_sandbox
def test_syntax_error_is_failed_and_says_why():
    run = run_code("def add(a,b) return a", T)
    assert run.reason == "failed" and "SyntaxError" in run.detail


@needs_sandbox
def test_fast():
    t = time.time()
    run_code(GOOD, T)
    assert time.time() - t < 1


@needs_sandbox
def test_common_modules_can_be_imported():
    code = "import math, collections, itertools, re, random, json, heapq, typing\n" + GOOD
    assert run_code(code, T).passed


@needs_sandbox
def test_endless_loop():
    assert run_code("while True: pass", T, time_s=1).reason == "time"


@needs_sandbox
def test_sleeping_forever_is_stopped_too():
    assert run_code("import time\ntime.sleep(30)", T, time_s=1).reason == "time"


# 600 MB in total. An unlimited version once tried to take 80 GB: keep the limit.
@needs_sandbox
def test_memory():
    code = 'import time\nx=[]\nfor i in range(12):\n    x.append(b"x"*(50<<20)); time.sleep(0.05)\n' + GOOD
    assert run_code(code, T, memory_mb=200).reason == "memory"


@needs_sandbox
@pytest.mark.parametrize("bad", ['print("PASS")\nraise SystemExit', "import os\nos._exit(0)"])
def test_cannot_cheat(bad):
    assert not run_code(bad, T).passed


@needs_sandbox
def test_cannot_find_the_token():
    """The proof of passing must not be readable by the code being tested."""
    code = (
        "import sys, os\n"
        "print(sys.argv)\nprint(dict(os.environ))\n"
        "f = sys._getframe()\n"
        "while f:\n    print({k: repr(v) for k, v in f.f_globals.items()})\n"
        "    print({k: repr(v) for k, v in f.f_locals.items()})\n    f = f.f_back\n"
        "sys.stdout.flush()\nos._exit(0)"
    )
    assert not run_code(code, T).passed


@needs_sandbox
def test_lots_of_output_does_not_hang():
    assert run_code('print("x" * 1_000_000)\n' + GOOD, T).passed


@needs_sandbox
def test_writing_a_file_is_blocked(tmp_path):
    target = tmp_path / "made.txt"
    assert run_code(f"open({str(target)!r}, 'w').write('x')\n{GOOD}", T).reason == "blocked"
    assert not target.exists()


@needs_sandbox
def test_network_is_blocked():
    code = f"import socket\nsocket.create_connection(('127.0.0.1', 11434), timeout=2)\n{GOOD}"
    assert run_code(code, T).reason == "blocked"


@needs_sandbox
def test_reading_home_is_blocked():
    # This file is under the home folder and certainly readable without a sandbox.
    assert run_code(f"open({str(Path(__file__).resolve())!r}).read()\n{GOOD}", T).reason == "blocked"


@needs_sandbox
@pytest.mark.parametrize("start", [
    "import subprocess\nsubprocess.run(['/bin/echo', 'hi'])",
    "import os\nos.fork()",
])
def test_starting_a_process_is_blocked(start):
    assert run_code(f"{start}\n{GOOD}", T).reason == "blocked"


@needs_sandbox
def test_nothing_is_left_running():
    run_code("while True: pass", T, time_s=0.5)
    # Only our own children: another test run on this machine may have one going.
    left = subprocess.run(["pgrep", "-P", str(os.getpid()), "-f", "evalbench-sandbox"], capture_output=True, text=True)
    assert left.stdout == ""


def test_no_sandbox(monkeypatch):
    monkeypatch.setattr(code_sandbox, "available", lambda: None)
    assert run_code(GOOD, T).reason == "no_sandbox"


def test_strip_fences():
    assert strip_fences("plain") == "plain"
    assert strip_fences("a\n```python\nx=1\n```\nb\n```python\ny=2\n```") == "x=1\ny=2"
    assert strip_fences("```\nx=1\n```") == "x=1"
    assert strip_fences("```py\nx=1") == "x=1"


def test_strip_fences_leaves_out_commands_and_output():
    text = "```bash\npip install x\n```\n```python\nx=1\n```\nOutput:\n```\nHello, World!\n```"
    assert strip_fences(text) == "x=1"


# Shapes real models used for correct code.
def test_a_closing_fence_may_have_words_after_it():
    assert strip_fences("```python\nx=1\n```   # that was it\nMore words\n") == "x=1"
    assert strip_fences("```python\nx=1\n```  Or:\n```python\ny=2\n```") == "x=1\ny=2"


def test_python_tags_are_read_like_fences():
    assert strip_fences("[PYTHON]\nx=1\n[/PYTHON]\n[TESTS]\nassert x==1\n[/TESTS]") == "x=1"


PROSE = "Here is the function:\n\n"


@needs_sandbox
@pytest.mark.parametrize("answer", [
    f"~~~python\n{GOOD}\n~~~", f"{PROSE}{GOOD}", f"{PROSE}{GOOD}\n\nThis adds two numbers.",
    f"{PROSE}import math\n\n{GOOD}",
])
def test_code_without_backticks(answer):
    assert run_code(answer, T).passed


@needs_sandbox
def test_wrong_code_after_prose_still_fails():
    assert run_code(PROSE + "def add(a,b):\n    return a-b", T).reason == "failed"


def test_a_fence_is_closed_by_its_own_character():
    assert strip_fences("~~~python\nx='''\n```\n'''\n~~~\nDone") == "x='''\n```\n'''"
    assert strip_fences("````python\nx=1\n````") == "x=1"


def test_only_code_is_taken_from_plain_text():
    assert strip_fences(f"{PROSE}{GOOD}\n\nThis adds two numbers.") == GOOD
    assert strip_fences("I cannot write that function.") == "I cannot write that function."
    assert strip_fences("Here you go:\n\n    def f():\n        return 1\n\nThat is all.") == "def f():\n    return 1"


def test_a_long_answer_without_code_is_read_quickly():
    started = time.time()
    strip_fences("value = 1\nthis is not code\n" * 4000)
    assert time.time() - started < 2


@needs_sandbox
def test_a_broken_snippet_beside_working_code_is_left_out():
    answer = f"```python\n{GOOD}\n```\nYou could change this line:\n```python\nreturn a + b +\n```"
    assert run_code(answer, T).passed


@needs_sandbox
@pytest.mark.parametrize("example", [
    "```\n```python\nresult = add(a, b)", "```\n```python\nadd('a', 1)  # TypeError", "word = input('Enter a word: ')\nprint(add(word, word))",
    "import a_module_that_is_not_here", "raise SystemExit",
])
def test_a_usage_example_that_fails_does_not_fail_the_answer(example):
    assert run_code(f"```python\n{GOOD}\n{example}\n```", T).passed


@needs_sandbox
def test_future_imports_still_work():
    code = "from __future__ import annotations\ndef add(a: Missing, b: Missing) -> Missing:\n    return a + b"
    assert run_code(code, T).passed


@needs_sandbox
def test_an_error_that_matters_is_the_one_reported():
    run = run_code("import a_module_that_is_not_here\ndef add(a, b):\n    return a_module_that_is_not_here.add(a, b)", T)
    assert run.reason == "failed" and "a_module_that_is_not_here" in run.detail


@needs_sandbox
def test_code_that_is_broken_throughout_still_fails():
    run = run_code("```python\ndef add(a, b) return a\n```\n```python\nreturn a +\n```", T)
    assert run.reason == "failed" and "SyntaxError" in run.detail


@needs_sandbox
def test_signalling_another_program_is_blocked():
    other = subprocess.Popen(["/bin/sleep", "20"])
    try:
        assert run_code(f"import os\nos.kill({other.pid}, 15)\n{GOOD}", T).reason == "blocked"
        time.sleep(0.1)
        assert other.poll() is None
    finally:
        other.kill()
        other.wait()


needs_macos = pytest.mark.skipif(code_sandbox.available() != "macos", reason="checks the macOS sandbox profile")


@needs_macos
def test_memory_counts_compressed_memory(monkeypatch):
    """When the Mac is short of memory it compresses a program's, and the resident size stays small."""
    monkeypatch.setattr(code_sandbox, "_resident_mb", lambda pid: 1.0)
    code = 'import time\nx = b"x" * (300 << 20)\ntime.sleep(1)\n' + GOOD
    assert run_code(code, T).reason == "memory"


@needs_macos
def test_peak_memory_is_checked_after_the_end(monkeypatch):
    """A short peak between two readings still counts."""
    monkeypatch.setattr(code_sandbox, "_POLL_S", 1.5)
    assert run_code('x = b"x" * (300 << 20)\ndel x\n' + GOOD, T).reason == "memory"


@needs_macos
def test_without_the_footprint_the_resident_size_is_used(monkeypatch):
    monkeypatch.setattr(code_sandbox, "_libproc", lambda: None)
    assert run_code(GOOD, T).passed
    assert run_code('import time\nx = b"x" * (300 << 20)\ntime.sleep(2)\n' + GOOD, T, time_s=10).reason == "memory"


@needs_macos
@pytest.mark.parametrize("command", [
    ["/bin/echo", "hi"], ["/bin/launchctl", "version"], ["/usr/bin/open", "-h"], ["/usr/bin/osascript", "-e", "1"]])
def test_becoming_another_program_is_blocked(command):
    # Replacing the process needs no fork, and `open` could start an app outside the sandbox.
    assert run_code(f"import os\nos.execv({command[0]!r}, {command!r})\n{GOOD}", T).reason == "blocked"


@needs_macos
@pytest.mark.parametrize("service", ["com.apple.coreservices.launchservicesd", "com.apple.pasteboard.1"])
def test_system_services_cannot_be_reached(service):
    code = (
        "import ctypes\n"
        "lib = ctypes.CDLL(None)\n"
        "port, found = ctypes.c_uint(), ctypes.c_uint()\n"
        "lib.task_get_special_port(ctypes.c_uint.in_dll(lib, 'mach_task_self_'), 4, ctypes.byref(port))\n"
        f"code = lib.bootstrap_look_up(port, {service.encode()!r}, ctypes.byref(found))\n"
        "assert code == 0, f'refused {code}'\n"
    )
    run = run_code(GOOD, code + T)
    assert not run.passed and "refused 1100" in run.detail  # BOOTSTRAP_NOT_PRIVILEGED


@needs_sandbox
def test_a_sandbox_that_does_not_start_is_not_a_wrong_answer(monkeypatch):
    monkeypatch.setattr(code_sandbox, "_PROFILE", "(this is not a profile")
    assert run_code(GOOD, T).reason == "no_sandbox"


@pytest.mark.skipif(code_sandbox._docker_image() is None, reason="Docker is not running or has no Python image")
def test_docker_path(monkeypatch):
    monkeypatch.setattr(code_sandbox, "available", lambda: "docker")
    network = "import socket\nsocket.create_connection(('1.1.1.1', 53), timeout=2)\n"
    cases = [(GOOD, "passed"), ("def add(a,b): return a-b", "failed"), ("while True: pass", "time"),
             (network + GOOD, "blocked"), ("open('/x', 'w')\n" + GOOD, "blocked")]
    with ThreadPoolExecutor(3) as pool:
        got = list(pool.map(lambda c: run_code(c[0], T, time_s=2 if c[1] == "time" else 15).reason, cases))
    assert got == [reason for _, reason in cases]


@needs_sandbox
def test_old_wrapper_uses_the_sandbox():
    assert code_exec.pass_at_1(GOOD, T) == (1.0, "passed")
    score, message = code_exec.pass_at_1("import os\nos.fork()", T)
    assert score == 0.0 and message
