import os
import subprocess
import sys
from pathlib import Path

from backend import database, security

REPO = Path(__file__).resolve().parent.parent


def test_the_suite_cannot_open_the_real_database():
    path = Path(database.engine.url.database).resolve()
    assert path != REPO / "evalbench.db"
    assert REPO not in path.parents


def test_the_suite_does_not_use_the_real_key_file():
    assert security._get_key_path() != Path.home() / ".evalbench_key"


def test_the_browser_tests_cannot_fill_a_database_outside_a_temporary_folder():
    target = REPO / "never-made.db"
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{target}"}
    done = subprocess.run([sys.executable, "-m", "tests.browser.seed"], cwd=REPO, env=env, capture_output=True, text=True)
    assert done.returncode != 0 and "temporary folder" in done.stderr
    assert not target.exists()
