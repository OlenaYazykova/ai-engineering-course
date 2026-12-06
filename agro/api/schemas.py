"""The input and the output of the API (Pydantic). A request that does not match gets 422 before any limit, cache
or model; nothing the client sends reaches the agent unchecked."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .config import from_toml

_CFG = from_toml()
MAX_CHARS = int(_CFG.get("question_max_chars", 2000))
BATCH_MAX = int(_CFG.get("batch_max", 20))
SESSION_ID = r"^[A-Za-z0-9_-]{8,64}$"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _question(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("the question is empty")
    return v


class AskRequest(Strict):
    question: str = Field(min_length=1, max_length=MAX_CHARS, description="Питання агенту (українською або англійською)")
    session_id: str | None = Field(default=None, pattern=SESSION_ID,
                                   description="Розмова: попередні питання й відповіді цієї сесії йдуть в контекст")

    _strip = field_validator("question")(_question)


class Source(BaseModel):
    doc_id: str                     # a bulletin; for the field data "mcp:<tool>" (kind "data")
    title: str | None = None
    period: str | None = None
    kind: Literal["doc", "data", "weather"] = "doc"
    source: str | None = None       # the field data: the product (MODIS MCD15A3H, ERA5-Land, Sentinel-3); the weather: Open-Meteo
    field_id: str | None = None
    group: dict[str, str] | None = None
    metric: str | None = None
    place: str | None = None        # the weather (kind "weather", "tool:get_weather" / "tool:get_forecast"): the place,
    latitude: float | None = None   # the point, the days and their totals
    longitude: float | None = None
    forecast: bool | None = None
    days: list[dict] | None = None
    summary: dict | None = None


class PendingAction(BaseModel):
    id: str
    tool: str
    args: dict


class Usage(BaseModel):
    tokens_in: int = 0
    tokens_out: int = 0
    tokens_cached: int = 0      # of tokens_in: served from the prompt cache of the provider
    usd: float = 0.0
    steps: int = 0
    tool_calls: int = 0


class AskResponse(BaseModel):
    answer: str
    sources: list[Source] = []
    stop: str
    partial: bool = False
    withdrawn: bool = False
    cached: bool = False
    pending_action: PendingAction | None = None
    denied: list[dict[str, str]] = []   # the calls refused by the rights of the key (403): what they asked for
    session_id: str | None = None
    trace_id: str
    model: str
    fallback: bool = False          # the fallback model answered (the primary failed or its circuit is open)
    stale: bool = False             # no model answered: the last good answer to this question, of `answered_at`
    answered_at: str | None = None
    seconds: float = 0.0
    usage: Usage = Usage()


class BatchRequest(Strict):
    questions: list[str] = Field(min_length=1, max_length=BATCH_MAX)

    @field_validator("questions")
    @classmethod
    def _each(cls, v: list[str]) -> list[str]:
        out = []
        for q in v:
            q = _question(q)
            if len(q) > MAX_CHARS:
                raise ValueError(f"a question is longer than {MAX_CHARS} characters")
            out.append(q)
        return out


class JobAccepted(BaseModel):
    job_id: str
    status: Literal["queued"] = "queued"
    total: int


class JobResult(BaseModel):
    question: str
    answer: str | None = None
    cached: bool = False
    stop: str | None = None
    trace_id: str | None = None
    usd: float = 0.0
    error: str | None = None


class JobStatus(BaseModel):
    job_id: str
    status: Literal["queued", "running", "done", "failed", "interrupted"]
    processed: int
    total: int
    results: list[JobResult]
    created_at: str
    updated_at: str
    error: str | None = None


class ApprovalDecision(Strict):
    approve: bool


class Approval(BaseModel):
    id: str
    tool: str
    args: dict
    status: Literal["pending", "approved", "rejected"]
    created_at: str
    decided_at: str | None = None
    result: dict | None = None
    trace_id: str | None = None


class FeedbackRequest(Strict):
    rating: Literal["up", "down", "fix"]
    comment: str = Field(default="", max_length=500)
    trace_id: str | None = Field(default=None, max_length=64)


class FeedbackResponse(BaseModel):
    recorded: bool
    rule: str | None = None


class Memory(BaseModel):
    facts: dict[str, str]
    rules: list[str]


class Limits(BaseModel):
    rate_per_minute: int
    used_this_minute: int
    budget_usd_per_day: float
    used_usd_today: float


class Me(BaseModel):
    user: str
    name: str
    clusters: list[str]
    key_id: str
    limits: Limits
    monitor: bool = False           # the tab of the monitoring (config.toml [api] monitor_users)


class Health(BaseModel):
    status: Literal["ok", "starting", "degraded"]
    redis: str
    index: str
    mcp: dict[str, str]
    model: str
    fake_llm: bool = False
    ready_seconds: float | None = None
    rerank_cache: bool = True       # AGRO_RERANK_CACHE=0: the scores of the reranker are computed every time
    fallback_model: str | None = None    # the model after a timeout, 429 or 5xx of the primary (step 5)
    breaker: str | None = None      # the circuit of the primary model: closed / open / half_open
    warning: str | None = None
