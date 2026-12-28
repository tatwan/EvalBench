"""Without the internet, a scoring model that is not on this computer must not be looked for again for every answer."""
import sys
from types import SimpleNamespace

import pytest

from backend.scoring import bertscore, lazy_model
from backend.scoring.lazy_model import LazyModel


def test_a_model_that_cannot_be_loaded_is_not_tried_again_at_once(monkeypatch):
    now, tries = [0.0], []
    monkeypatch.setattr(lazy_model.time, "monotonic", lambda: now[0])

    def load():
        tries.append(1)
        if len(tries) == 1:
            raise OSError("no internet")
        return "model"
    model = LazyModel(load)
    for _ in range(3):
        with pytest.raises(Exception, match="no internet"):
            model.get()
    assert len(tries) == 1
    now[0] = lazy_model.WAIT_S + 1
    assert (model.get(), model.get(), len(tries)) == ("model", "model", 2)


def test_bertscore_is_not_tried_again_at_once_either(monkeypatch):
    tries = []

    class Broken:
        def compute(self, **_):
            tries.append(1)
            raise OSError("no internet")
    monkeypatch.setattr(bertscore, "_scorer", None)
    monkeypatch.setattr(bertscore, "_model_ready", False)
    monkeypatch.setattr(bertscore, "_failed_at", None, raising=False)
    monkeypatch.setitem(sys.modules, "bert_score", SimpleNamespace(score=lambda *_, **__: 1 / 0))
    monkeypatch.setattr(bertscore, "_get_scorer", lambda: Broken())
    assert [bertscore.compute(["a"], ["b"]) for _ in range(3)] == [{}, {}, {}]
    assert len(tries) == 2  # with and without its baseline, once


def test_a_download_that_was_cut_short_is_still_needed(monkeypatch, tmp_path):
    monkeypatch.setattr(bertscore, "_hf_cache_roots", lambda: [tmp_path])
    blobs = tmp_path / "models--roberta-large" / "blobs"
    blobs.mkdir(parents=True)
    (blobs / "abc.incomplete").touch()
    assert not bertscore._has_cached_model()
    (blobs / "abc.incomplete").rename(blobs / "abc")
    assert bertscore._has_cached_model()
