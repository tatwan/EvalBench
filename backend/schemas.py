from datetime import datetime
from typing import Any, Optional, Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic.alias_generators import to_camel

from backend.services import providers


class CamelModel(BaseModel):
    """Base model that serializes to camelCase for the frontend."""
    model_config = ConfigDict(
        from_attributes=True,
        alias_generator=to_camel,
        populate_by_name=True,
        protected_namespaces=(),  # suppress model_ prefix warnings on field names
    )



# --- Models ---

class Votes(CamelModel):
    won: int = 0
    total: int = 0


class ModelOut(CamelModel):
    id: int
    name: str
    family: Optional[str] = None
    params: Optional[str] = None
    quantization: Optional[str] = None
    size_gb: Optional[float] = None
    is_installed: Optional[bool] = None  # None: Ollama is off, so nobody can tell
    abilities: list[str] = Field(default_factory=list)  # as Ollama names them; empty when it does not say
    kind: Literal["answers", "embeddings"] = "answers"
    votes: Votes = Field(default_factory=Votes)

    @field_validator("name")
    @classmethod
    def without_company(cls, name: str) -> str:
        return providers.shown(name)


# --- Eval Runs ---

TaskType = Literal[
    "summarization",
    "qa",
    "chat",
    "translation",
    "code",
    "reasoning",
    "knowledge",
    "rag",
    "embedding",
    "classification",
    "safety",
]


class EvalRunConfig(CamelModel):
    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        protected_namespaces=(),
        extra="allow",
    )

    model_ids: list[int] = Field(default_factory=list)
    cloud_models: list[str] = Field(default_factory=list, alias="cloudModels")
    task_type: TaskType = "qa"
    benchmark_keys: list[str] = Field(default_factory=list)
    dataset_id: Optional[int] = Field(default=None, gt=0)
    dataset_item_count: Optional[int] = Field(default=None, ge=0)
    total_pairs: Optional[int] = Field(default=None, ge=0)
    completed_pairs: Optional[int] = Field(default=None, ge=0)
    error_count: Optional[int] = Field(default=None, ge=0)
    retry_count: Optional[int] = Field(default=None, ge=0)
    cache_hits: Optional[int] = Field(default=None, ge=0)
    duration_seconds: Optional[float] = Field(default=None, ge=0)
    bar: Optional[float] = Field(default=None, gt=0, le=1)
    use_judge: Optional[bool] = None
    judge_model: Optional[str] = None
    judge_provider: Optional[str] = None
    cancel_requested: Optional[bool] = None
    errors: list[str] = Field(default_factory=list)

class EvalRunOut(CamelModel):
    id: int
    timestamp: Optional[datetime] = None
    config_json: EvalRunConfig
    status: str


class EvalRunCreate(CamelModel):
    model_ids: list[int] = Field(default_factory=list)
    cloud_models: list[str] = []
    task_type: TaskType = "qa"
    benchmark_keys: list[str] = Field(default_factory=list)  # legacy compat
    dataset_id: Optional[int] = Field(default=None, gt=0)
    bar: float = Field(default=0.7, gt=0, le=1)  # share of the questions that counts as good enough
    use_judge: bool = True  # False leaves the judge out of this run


class JudgeFacts(CamelModel):
    model: str
    ref: str                        # the same, with its company
    provider: Optional[str] = None  # None: it runs on this computer
    problem: Optional[str] = None   # why it cannot score anything


class NewRunFacts(CamelModel):
    """What New run has to say before a run starts."""
    code_problem: Optional[str] = None  # why code cannot be tested here
    judge: Optional[JudgeFacts] = None  # None: it is off in Settings, or none is chosen
    judged_tasks: list[TaskType]        # where a judge gives scores
    judge_requests: dict[str, int]      # how often it is asked about each answer, by task
    summaries_download: bool            # a first run of summaries fetches a large scoring model


class VerdictOut(CamelModel):
    kind: Literal["pick", "none", "waiting", "no_pick_task"]
    wording: str
    pick: Optional[int] = None
    runner_up: Optional[int] = None
    best: Optional[int] = None
    bigger: Optional[int] = None
    split: Optional[tuple[int, int]] = None
    p_value: Optional[float] = None
    needs_you: list[tuple[int, int]]  # (model id, item id)
    scores: dict[int, Optional[int]]
    total: int
    unclear: dict[int, int]  # model id -> how many of its answers are unclear, if any
    bar_count: int  # right answers that clear the bar; 0 where there is no bar


# --- One run, for the pages ---

SpeedUnit = Literal["tokens", "texts"]
CellResult = Literal["right", "wrong", "unclear", "unchecked", "none"]  # none: no answer, or not yet


class SheetModel(CamelModel):
    id: int
    run_id: int  # where its answers are: in a comparison, two models can come from two runs
    name: str
    size_gb: Optional[float] = None
    tps: Optional[float] = None
    speed_unit: SpeedUnit = "tokens"
    cloud: bool = False
    ref: Optional[str] = None  # a cloud model with its company, to ask it again
    installed: Optional[bool] = None  # None: Ollama is off, so nobody can tell
    thinks_first: bool = False


class SheetItem(CamelModel):
    id: int
    question: str  # cut to 300 characters
    expected: str


class SheetCell(CamelModel):
    model_id: int
    item_id: int
    answer_id: Optional[int] = None
    result: CellResult
    found: Optional[str] = None
    decided_by: Optional[str] = None
    cut_off: bool = False
    failed: bool = False  # it was asked and gave no answer; without this, "none" means not asked yet
    score: Optional[float] = None  # the lead score, for tasks that have one


class Measure(CamelModel):
    key: str
    label: str
    help: str
    values: dict[int, Optional[float]]  # model id -> average, from 0 to 1


class JudgeSheet(CamelModel):
    """What a judge said about a run, and what is left to ask it."""
    state: Literal["none", "partly", "done", "going"]
    model: Optional[str] = None      # whose scores these are, or who was asked and failed
    scored: int                      # answers with every score
    total: int                       # answers that can be scored
    requests: int                    # what is left to ask
    problem: Optional[str] = None    # why it stopped, or why it was never asked
    measures: list[Measure]
    now: Optional[str] = None        # the judge that would be asked now
    provider: Optional[str] = None   # its company, or None: it runs on this computer
    why_not: Optional[str] = None    # why it cannot be asked now
    done: int = 0                    # while it is going: requests answered, of `asking`
    asking: int = 0


class RunSheet(CamelModel):
    run_id: int
    status: str
    phase: Optional[str] = None
    timestamp: Optional[datetime] = None
    task: TaskType
    dataset_id: Optional[int] = None
    dataset_title: str
    evidence: Optional[str] = None
    evidence_reason: Optional[str] = None
    size_limits: list[float]
    models: list[SheetModel]
    items: list[SheetItem]
    cells: list[SheetCell]
    lead: Optional[Measure] = None
    measures: list[Measure]
    problems: list[str]
    notes: list[str]
    judge: Optional[JudgeSheet] = None  # None: nothing to judge here, an old run, or a run that is still going


class ComparisonOut(CamelModel):
    sheet: RunSheet
    verdict: VerdictOut


class FullItem(CamelModel):
    id: int
    question: str
    expected: str
    context: Optional[str] = None


class Judged(CamelModel):
    key: str
    label: str
    score: int  # from 1 to 5
    reason: str


class ItemAnswer(CamelModel):
    model_id: int
    answer_id: Optional[int] = None
    text: str
    cut_short: bool = False  # an old run kept only the start
    status: Literal["answered", "failed", "cut_off", "missing"]
    output_tokens: Optional[int] = None
    result: CellResult
    found: Optional[str] = None
    reason: str = ""
    decided_by: Optional[str] = None
    score: Optional[float] = None
    judged: list[Judged] = Field(default_factory=list)


class ItemAnswers(CamelModel):
    item: FullItem
    answers: list[ItemAnswer]


class SummaryModel(CamelModel):
    id: int
    name: str
    tps: Optional[float] = None
    speed_unit: SpeedUnit = "tokens"


class RunSummary(CamelModel):
    id: int
    timestamp: Optional[datetime] = None
    status: str
    phase: Optional[str] = None
    task: TaskType
    dataset_id: Optional[int] = None
    dataset_title: str
    models: list[SummaryModel]
    evidence: Optional[str] = None
    evidence_reason: Optional[str] = None
    verdict: VerdictOut
    duration_s: Optional[float] = None
    pairs: int  # how many answers it has, failed ones too


# --- Answers ---

class DecisionIn(CamelModel):
    result: Literal["right", "wrong"]


class DecisionOut(CamelModel):
    answer_id: int
    result: Literal["right", "wrong", "unclear", "unchecked"]
    decided_by: Optional[Literal["rule", "you"]] = None  # None: nothing has decided it
    found: Optional[str] = None
    reason: str = ""


# --- Settings ---
class SettingBase(CamelModel):
    key: str
    value: str | None = None

class SettingOut(SettingBase):
    is_set: bool = False  # a key that is saved is never sent, only that there is one

class SettingUpdate(CamelModel):
    value: str | None = None


class SettingConnectionTestIn(CamelModel):
    target: Literal["ollama", "judge"]
    ollama_host: str | None = None
    judge_model: str | None = None


class SettingConnectionTestOut(CamelModel):
    target: str
    ok: bool
    message: str
    details: str | None = None
    sample: str | None = None   # what a judge was asked to score
    score: int | None = None    # from 1 to 5
    reason: str | None = None


class CloudModelOut(CamelModel):
    id: str  # with its company
    label: str
    created: float | None = None              # seconds
    price: tuple[float, float] | None = None  # dollars for a million tokens: asked, answered
    capabilities: list[str]


class ProviderOut(CamelModel):
    id: str
    name: str
    has_key: bool
    state: Literal["no_key", "unchecked", "works", "refused", "no_credit", "not_allowed", "no_model", "private", "busy", "offline", "other"]
    message: str
    said: str | None = None
    checked_at: datetime | None = None
    read_at: datetime | None = None
    models: list[CloudModelOut]


# --- Run Schemas ---

class GoldenDatasetOut(CamelModel):
    id: int
    name: str
    source: Optional[str] = None
    created_at: Optional[datetime] = None
    schema_version: Optional[int] = None
    item_count: int = 0
    title: str
    benchmark: Optional[str] = None
    task: Optional[TaskType] = None
    built_in: bool = False
    run_count: int = 0


class GoldenItemIn(CamelModel):
    input: str = Field(min_length=1)
    expected_output: str = Field(min_length=1)
    context: Optional[str] = None
    tags: Any = None
    difficulty: Optional[str] = None


class GoldenItemOut(CamelModel):
    id: int
    dataset_id: int
    input: str
    expected_output: str
    context: Optional[str] = None
    tags: Any = None
    difficulty: Optional[str] = None


class GoldenDatasetDetailOut(GoldenDatasetOut):
    items: list[GoldenItemOut]


class GoldenDatasetCreate(CamelModel):
    name: str = Field(min_length=1)
    source: Optional[str] = None
    task: Optional[TaskType] = None
    items: list[GoldenItemIn] = Field(min_length=1)


class GoldenDatasetTaskIn(CamelModel):
    task: TaskType


class GoldenDatasetImport(CamelModel):
    name: str = Field(min_length=1)
    source: Optional[str] = None
    task: Optional[TaskType] = None
    format: Literal["json", "csv"]
    content: str = Field(min_length=1)


class GoldenDatasetImportPreviewOut(CamelModel):
    count: int
    items: list[GoldenItemIn]  # the first few
    warnings: list[str] = Field(default_factory=list)  # expected answers that do not suit the check


# --- Arena ---

class ArenaBattleOut(CamelModel):
    id: int
    model_a_id: int
    model_b_id: int
    prompt: str
    winner: str
    timestamp: Optional[datetime] = None


class ArenaVoteIn(CamelModel):
    model_a_id: int
    model_b_id: int
    prompt: str
    winner: Literal["model_a", "model_b", "tie"]


class EloRatingOut(CamelModel):
    model_id: int
    rating: int
    games_played: int
    last_updated: Optional[datetime] = None


class LeaderboardEntry(CamelModel):
    model: ModelOut
    rating: EloRatingOut


class ArenaMatchupOut(CamelModel):
    prompt: str
    model_a: ModelOut
    model_b: ModelOut
    output_a: str
    output_b: str
    problem_a: Optional[str] = None  # why there is no answer, so there is nothing to vote on
    problem_b: Optional[str] = None


# --- The guide ---

class ScoreGuideOut(CamelModel):
    key: str
    label: str
    help: str
    tasks: list[TaskType]


# --- Ollama ---

class OllamaStatusOut(BaseModel):
    model_config = ConfigDict(protected_namespaces=())
    running: bool
    model_count: int
    error: Optional[str] = None
