from fastapi import APIRouter

from backend.schemas import ScoreGuideOut
from backend.services.task_info import SCORES_SHOWN, SCORE_WORDS

router = APIRouter(prefix="/api/guide", tags=["guide"])


@router.get("", response_model=list[ScoreGuideOut])
def get_guide():
    """Every score a run can show, under the name its page uses, and the tasks that show it."""
    tasks = {key: [task for task, keys in SCORES_SHOWN.items() if key in keys] for key in SCORE_WORDS}
    return [ScoreGuideOut(key=key, label=label, help=help_, tasks=tasks[key]) for key, (label, help_) in SCORE_WORDS.items() if tasks[key]]
