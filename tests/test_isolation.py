from pathlib import Path

from backend import database, security

REPO = Path(__file__).resolve().parent.parent


def test_the_suite_cannot_open_the_real_database():
    path = Path(database.engine.url.database).resolve()
    assert path != REPO / "evalbench.db"
    assert REPO not in path.parents


def test_the_suite_does_not_use_the_real_key_file():
    assert security._get_key_path() != Path.home() / ".evalbench_key"
