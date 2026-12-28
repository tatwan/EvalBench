from sqlalchemy import text

from backend.database import SessionLocal, engine


def test_many_pages_at_once_never_wait_for_a_connection():
    """Routes that wait for one hold up the loop that would give the others back, so the app stood still for 30 seconds each."""
    engine.pool._timeout = 0.2  # so that a failure is quick
    sessions = [SessionLocal() for _ in range(40)]
    try:
        for session in sessions:
            assert session.execute(text("SELECT 1")).scalar() == 1
    finally:
        for session in sessions:
            session.close()
