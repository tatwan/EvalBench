"""A model that is loaded when it is first needed, and may have to be downloaded for that."""
import threading
import time
from typing import Any, Callable

WAIT_S = 600  # after a failure, before it is tried again


class LazyModel:
    def __init__(self, load: Callable[[], Any]):
        self._load, self._lock = load, threading.Lock()
        self._model: Any = None
        self._failed_at: float | None = None
        self._problem = ""

    def get(self) -> Any:
        with self._lock:
            if self._model is None:
                if self._failed_at is not None and time.monotonic() - self._failed_at < WAIT_S:
                    raise RuntimeError(f"Its model could not be loaded: {self._problem}")
                try:
                    self._model = self._load()
                except Exception as error:
                    self._failed_at, self._problem = time.monotonic(), str(error)
                    raise
            return self._model
