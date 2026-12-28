"""
Send a run's progress to every page that is watching it.

Events are kept nowhere. The first one on every connection is "watching": the page
answers it by reading the run, so nothing is lost between the two. That is also how
a page that was refreshed, or lost its connection, catches up.
"""
import asyncio
from typing import AsyncIterator, Callable

KEEPALIVE_S = 15
MOST_BEHIND = 1000  # events; past this a watcher is let go, and its browser connects again

_watchers: dict[int, set[asyncio.Queue]] = {}


def _forget(run_id: int, queue: asyncio.Queue) -> None:
    here = _watchers.get(run_id, set())
    here.discard(queue)
    if not here:
        _watchers.pop(run_id, None)


def publish(run_id: int, event: dict) -> None:
    """To everyone watching. Never waits, so a slow page cannot hold up a run. Call it from the event loop."""
    for queue in list(_watchers.get(run_id, ())):
        if queue.qsize() < MOST_BEHIND:
            queue.put_nowait(event)
            continue
        _forget(run_id, queue)
        while not queue.empty():
            queue.get_nowait()
        queue.put_nowait(None)


async def watch(run_id: int, ended: Callable[[], str | None]) -> AsyncIterator[dict]:
    """`ended` gives the final status once the run is over. It is asked after listening starts, so no end is missed."""
    queue: asyncio.Queue = asyncio.Queue()
    _watchers.setdefault(run_id, set()).add(queue)
    try:
        yield {"type": "watching"}
        event = _end(ended)
        while True:
            if event is None:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_S)
                    if event is None:
                        return  # too far behind
                except asyncio.TimeoutError:
                    # Still going, most likely: one long answer can take many minutes.
                    event = _end(ended) or {"type": "keepalive", "done": False}
            yield event
            if event.get("done"):
                return
            event = None
    finally:
        _forget(run_id, queue)


def _end(ended: Callable[[], str | None]) -> dict | None:
    status = ended()
    return {"type": "done", "status": status, "done": True} if status else None
