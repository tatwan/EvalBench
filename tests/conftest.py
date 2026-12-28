import itertools
import os
import tempfile
from pathlib import Path

# The app opens its own database at startup and in background runs, not only
# through get_db. Point it at a temporary one before anything imports backend,
# so running the tests can never touch the real evalbench.db or key file.
_TMP = Path(tempfile.mkdtemp(prefix="evalbench-tests-"))
os.environ["DATABASE_URL"] = f"sqlite:///{_TMP / 'app.db'}"
os.environ["EVALBENCH_SECRET_KEY_FILE"] = str(_TMP / "key")
# A test must never download a scoring model of more than 1 GB.
os.environ["HF_HUB_OFFLINE"] = os.environ["TRANSFORMERS_OFFLINE"] = "1"

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from backend import models as db_models
from backend.database import Base, get_db
from backend.main import app
from backend.services import answers
from fastapi.testclient import TestClient

TEST_DATABASE_URL = "sqlite:///:memory:"


@pytest.fixture(scope="session")
def engine():
    e = create_engine(
        TEST_DATABASE_URL,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=e)
    yield e
    Base.metadata.drop_all(bind=e)


@pytest.fixture()
def db(engine):
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture()
def own_db():
    """A database that no other test shares. A file can use it as its `db`."""
    e = create_engine(TEST_DATABASE_URL, connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=e)
    session = sessionmaker(autocommit=False, autoflush=False, bind=e)()
    yield session
    session.close()
    e.dispose()


@pytest.fixture()
def client(db):
    app.dependency_overrides[get_db] = lambda: db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


_n = itertools.count(1)


@pytest.fixture()
def make_run(db):
    """
    A run with one row of results per model. None: the model was never asked. "failed": it gave no answer.
    Model n is n GB. The returned items are in order.
    """
    def make(task="reasoning", status="completed", results=(("right", "right"), ("right", "wrong")), dataset=None,
             models=None, **config):
        n = next(_n)
        items = db.query(db_models.GoldenItem).filter_by(dataset_id=dataset.id).all() if dataset else []
        dataset = dataset or db_models.GoldenDataset(name=f"set-{n}", source="manual", task=task)
        models = models or [db_models.Model(name=f"model-{n}-{i}", size_gb=i + 1.0) for i in range(len(results))]
        db.add_all([dataset, *models])
        db.flush()
        items = items or [
            db_models.GoldenItem(dataset_id=dataset.id, input=f"Question {i}", expected_output="1") for i in range(len(results[0]))]
        run = db_models.EvalRun(status=status, config_json={
            "taskType": task, "datasetId": dataset.id, "modelIds": [m.id for m in models], **config})
        db.add_all([run, *items])
        db.commit()
        for model, row in zip(models, results):
            for item, result in zip(items, row):
                if not result:
                    continue
                failed = result == "failed"
                a = answers.save_answer(
                    db, run_id=run.id, model_id=model.id, item_id=item.id, text="" if failed else "1",
                    status="failed" if failed else "answered", tokens_per_second=None if failed else 40.0)
                if not failed:
                    answers.add_check(db, a.id, "correct", "rule", result, reason="The rule said so.", found="1")
        return run, models, items
    return make
