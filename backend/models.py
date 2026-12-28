from datetime import datetime, timezone
from sqlalchemy import (
    Column, Integer, String, Float, Text, ForeignKey, JSON, Boolean, Index, UniqueConstraint
)
from sqlalchemy.sql import func
from backend.database import Base, FlexibleDateTime



class Model(Base):
    __tablename__ = "models"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False, unique=True)
    family = Column(String, nullable=True)
    params = Column(String, nullable=True)
    quantization = Column(String, nullable=True)
    size_gb = Column(Float, nullable=True)


class EvalRun(Base):
    __tablename__ = "eval_runs"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=True) # E17
    timestamp = Column(FlexibleDateTime, server_default=func.now(), default=lambda: datetime.now(timezone.utc)) # B8
    status = Column(String(50), default="pending")  # pending, running, completed, failed
    config_json = Column(JSON, nullable=True)  # Store criteria, taskType, etc.


class Setting(Base):
    __tablename__ = "settings"
    key = Column(String(100), primary_key=True, index=True)
    value = Column(String(1000), nullable=True)


class EvalResult(Base):
    __tablename__ = "eval_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, ForeignKey("eval_runs.id"), nullable=False)
    model_id = Column(Integer, ForeignKey("models.id"), nullable=False)
    metric_name = Column(String, nullable=False)
    score = Column(Float, nullable=False)
    error = Column(Boolean, default=False, nullable=False)
    raw_output = Column(Text, nullable=True)
    item_id = Column(Integer, ForeignKey("golden_items.id"), nullable=True, index=True) # E14

    __table_args__ = (
        Index("ix_eval_results_run_model_metric", "run_id", "model_id", "metric_name"), # E15
    )


class Answer(Base):
    """What a model said, in full. Decisions about it live in checks."""
    __tablename__ = "answers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    run_id = Column(Integer, ForeignKey("eval_runs.id"), nullable=False)
    model_id = Column(Integer, ForeignKey("models.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("golden_items.id"), nullable=False, index=True)
    trial = Column(Integer, nullable=False, default=0)
    text = Column(Text, nullable=True)
    thinking = Column(Text, nullable=True)
    status = Column(String(20), nullable=False)  # answered, failed, cut_off
    prompt_tokens = Column(Integer, nullable=True)
    output_tokens = Column(Integer, nullable=True)
    tokens_per_second = Column(Float, nullable=True)
    total_s = Column(Float, nullable=True)
    settings = Column(JSON, nullable=True)
    model_digest = Column(String, nullable=True)
    created_at = Column(FlexibleDateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (
        UniqueConstraint("run_id", "model_id", "item_id", "trial", name="uq_answers_run_model_item_trial"),
    )


class CheckRow(Base):
    """One decision or score about one answer. The one named "correct" says right or wrong."""
    __tablename__ = "checks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    answer_id = Column(Integer, ForeignKey("answers.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    result = Column(String(20), nullable=False)  # right, wrong, unclear, unchecked
    score = Column(Float, nullable=True)
    reason = Column(Text, nullable=True)
    found = Column(Text, nullable=True)
    decided_by = Column(String(20), nullable=False)  # rule, judge, you
    rule_version = Column(Integer, nullable=True)
    created_at = Column(FlexibleDateTime, default=lambda: datetime.now(timezone.utc))


class GoldenDataset(Base):
    __tablename__ = "golden_datasets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    source = Column(String, nullable=True)
    created_at = Column(FlexibleDateTime, default=lambda: datetime.now(timezone.utc))
    schema_version = Column(Integer, default=1)
    task = Column(String, nullable=True)  # None: made before datasets had one, and nobody has said


class GoldenItem(Base):
    __tablename__ = "golden_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    dataset_id = Column(Integer, ForeignKey("golden_datasets.id"), nullable=False)
    input = Column(Text, nullable=False)
    expected_output = Column(Text, nullable=False)
    context = Column(Text, nullable=True)
    tags = Column(JSON, nullable=True)
    difficulty = Column(String, nullable=True)
    metadata_ = Column("metadata", JSON, nullable=True) # E16 (using metadata_ for the property since metadata is reserved by SQLAlchemy Base)


class ArenaBattle(Base):
    __tablename__ = "arena_battles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    model_a_id = Column(Integer, ForeignKey("models.id"), nullable=False)
    model_b_id = Column(Integer, ForeignKey("models.id"), nullable=False)
    prompt = Column(Text, nullable=False)
    winner = Column(String, nullable=False)  # 'model_a', 'model_b', 'tie'
    timestamp = Column(FlexibleDateTime, default=lambda: datetime.now(timezone.utc))


class EloRating(Base):
    __tablename__ = "elo_ratings"

    model_id = Column(Integer, ForeignKey("models.id"), primary_key=True)
    rating = Column(Integer, nullable=False, default=1200)
    games_played = Column(Integer, nullable=False, default=0)
    last_updated = Column(FlexibleDateTime, default=lambda: datetime.now(timezone.utc))


class ResponseCache(Base):
    __tablename__ = "response_cache"

    key = Column(String(64), primary_key=True)  # SHA256 of model_name + prompt
    response = Column(Text, nullable=False)
    eval_count = Column(Integer, nullable=True)
    eval_duration = Column(Integer, nullable=True)
    created_at = Column(FlexibleDateTime, default=lambda: datetime.now(timezone.utc))
