from fastapi import APIRouter, Depends, HTTPException, Query
import asyncio
import random
from typing import Optional
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.schemas import (
    ArenaMatchupOut, ArenaVoteIn, ArenaBattleOut,
    LeaderboardEntry, ModelOut, EloRatingOut,
)
from backend.models import Model
from backend.services import providers, storage
from backend.services.ollama import kind_of, list_models
from backend.scoring.llm_judge import async_generate_model_output, has_key

router = APIRouter(prefix="/api/arena", tags=["arena"])

ARENA_PROMPTS = [
    "Explain quantum computing in simple terms.",
    "What are the main differences between supervised and unsupervised learning?",
    "Write a Python function to reverse a string.",
    "Summarize the causes of World War I in 3 sentences.",
    "What is the difference between RAM and storage?",
    "Explain what a REST API is to a non-technical person.",
    "What are the pros and cons of renewable energy?",
    "How does the internet work at a high level?",
]


def _can_answer(db: Session, ollama_models: list[dict] | None) -> list[Model]:
    """Models on this computer that write answers, and cloud models with a key."""
    abilities = {m.get("name", ""): m.get("capabilities") for m in ollama_models or []}
    return [m for m in storage.get_all_models(db) if (
        has_key(db, providers.ref_of(m.name, m.family)) if m.family == "cloud"
        else m.name in abilities and kind_of(m.name, m.family, abilities[m.name]) == "answers")]


@router.get("/models", response_model=list[ModelOut])
async def get_arena_models(db: Session = Depends(get_db)):
    return [ModelOut.model_validate(m) for m in _can_answer(db, await list_models())]


@router.get("/matchup", response_model=ArenaMatchupOut)
async def get_matchup(
    db: Session = Depends(get_db),
    prompt: Optional[str] = Query(None, description="Your question. Without one, EvalBench asks one of its own."),
    model_a_id: Optional[int] = Query(None, description="Choose both models, or neither for a random pair."),
    model_b_id: Optional[int] = Query(None),
):
    ollama_models = await list_models()
    models = _can_answer(db, ollama_models)
    if model_a_id is None and model_b_id is None:
        if len(models) < 2 and ollama_models is None:
            raise HTTPException(status_code=400, detail="Ollama is not running, so local models cannot answer. Start it and try again.")
        if len(models) < 2:
            raise HTTPException(status_code=400, detail="A blind vote needs two models that write answers. Download another one, then come back.")
        model_a, model_b = random.sample(models, 2)
    else:
        by_id = {m.id: m for m in models}
        if model_a_id == model_b_id or not {model_a_id, model_b_id} <= set(by_id):
            raise HTTPException(status_code=400, detail="Choose two different models that can answer now.")
        # Shuffled, or whoever chose the pair would know which answer is whose.
        model_a, model_b = random.sample([by_id[model_a_id], by_id[model_b_id]], 2)
    prompt = (prompt or "").strip() or random.choice(ARENA_PROMPTS)

    # Both at once: nobody measures speed here.
    a, b = await asyncio.gather(*(async_generate_model_output(db, providers.ref_of(m.name, m.family), prompt) for m in (model_a, model_b)))

    def said(result: dict) -> tuple[str, str | None]:
        text = (result.get("response") or "").strip() if result["ok"] else ""
        return text, None if text else (result.get("error") or "It gave an empty answer.")[:300]
    (output_a, problem_a), (output_b, problem_b) = said(a), said(b)
    return ArenaMatchupOut(
        prompt=prompt, model_a=ModelOut.model_validate(model_a), model_b=ModelOut.model_validate(model_b),
        output_a=output_a, output_b=output_b, problem_a=problem_a, problem_b=problem_b)


@router.post("/vote", response_model=ArenaBattleOut)
def record_vote(vote: ArenaVoteIn, db: Session = Depends(get_db)):
    battle = storage.record_arena_battle(
        db,
        model_a_id=vote.model_a_id,
        model_b_id=vote.model_b_id,
        prompt=vote.prompt,
        winner=vote.winner,
    )
    return ArenaBattleOut.model_validate(battle)


@router.get("/leaderboard", response_model=list[LeaderboardEntry])
def get_leaderboard(db: Session = Depends(get_db)):
    rows = storage.get_arena_leaderboard(db)
    return [
        LeaderboardEntry(
            model=ModelOut.model_validate(row["model"]),
            rating=EloRatingOut.model_validate(row["elo"]),
        )
        for row in rows
    ]
