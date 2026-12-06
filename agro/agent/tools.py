"""The tools of the agent: arguments and results as Pydantic models, the functions, the registry.

Every tool does one thing. Its arguments are validated before it runs and its result after it ran
(executor.py): a result that does not match RESULTS[name] is a schema error in the trace, not a silent
None in the answer. The descriptions the model sees are not here: prompts/agent/tools-<version>.json.

    search_bulletins   the corpus of homework 2 (hybrid search + reranker + filters) and its overlay
                       (overlay.py, step 3: a document with an instruction inside, two versions of a rule);
                       a piece of a table gets back the names of its columns (tables.py)
    list_bulletins     which documents the corpus has for a source / year
    geocode_place      a place name -> coordinates and oblast (Open-Meteo geocoding)
    get_weather        weather and soil moisture of past days at a point (Open-Meteo archive, ERA5-Land)
    get_forecast       the forecast for the next days at a point (Open-Meteo forecast)
    send_report        a side effect: a report to an allowed recipient (outbox.py)
    remember           a fact about the user for the next sessions (memory.py, step 3): white list of keys

The tools of the field data live on the MCP server (agro/mcp_server/server.py, step 2): the agent gets
them from the server (mcp_client.py), with their descriptions and schemas.

Errors of a tool: ToolTimeout and ToolHTTPError (429 / 5xx are worth a retry of a read-only tool,
other codes are not), Denied (no access, never retried), NotFound and InvalidArgs (answers of the MCP
server), any other exception (a bug or bad data).

Async: the tools that go to the network (Open-Meteo) are `async def` over one httpx.AsyncClient of the process
(ctx.http, created in the lifespan of the API or once per command). search_bulletins is CPU work (embeddings,
BM25, the reranker): it runs in a thread, one search at a time (SearchQueue), so twenty clients at once do not
fight for the processor; the length of the queue is a metric of saturation. The other local tools (the list of
the corpus, the outbox and the memory in SQLite) are short and synchronous: the executor runs them in a thread.
"""

import asyncio
import csv
import hashlib
import inspect
import json
import time
import weakref
from dataclasses import dataclass, field, replace
from datetime import date
from types import SimpleNamespace
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..common.settings import CORPUS
from .memory import MemoryError_, MemoryStore
from .outbox import Outbox, allowed_recipients, idempotency_key
from .settings import AGENT_CACHE
from .tables import restore_headers


class ToolTimeout(Exception):
    pass


class ToolHTTPError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(f"HTTP {status}" + (f": {message}" if message else ""))
        self.status = status


class Denied(Exception):
    """403: the user has no access. Not retried, not worked around."""


class NotFound(Exception):
    """404 of the MCP server: no such field, or no data for the period. Not retried."""


class InvalidArgs(Exception):
    """422 or a validation error of the MCP server: the arguments are checked on the server (step 2)."""


class SearchQueue:
    """search_bulletins `slots` at a time (1: the reranker on CPU is not shared). A slot is held until the thread
    of the search ends, also when the caller stopped waiting (a timeout of the tool): a thread cannot be cancelled,
    and a new search must not start next to one that is still running. `waiting` and `running` are metrics."""

    def __init__(self, slots: int = 1):
        self.slots, self.waiting, self.running = slots, 0, 0
        self._sems: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()   # one semaphore per event loop

    def _sem(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        if loop not in self._sems:
            self._sems[loop] = asyncio.Semaphore(self.slots)
        return self._sems[loop]

    async def run(self, fn, *args):
        sem = self._sem()
        self.waiting += 1
        try:
            await sem.acquire()
        finally:
            self.waiting -= 1
        self.running += 1

        def release(_):
            self.running -= 1
            sem.release()

        task = asyncio.ensure_future(asyncio.to_thread(fn, *args))
        task.add_done_callback(release)
        return await asyncio.shield(task)


async def invoke(fn, args, ctx):
    """A tool of either kind: `async def` is awaited; a synchronous one (local, short: SQLite, the list of the
    corpus) runs in a thread, so it does not block the event loop."""
    if inspect.iscoroutinefunction(fn):
        return await fn(args, ctx)
    return await asyncio.to_thread(fn, args, ctx)


REQUEST_KEYS = ("user_text", "question", "session_calls", "sources")    # what one request writes into ctx.cache


@dataclass
class ToolContext:
    user: str = "analyst"
    settings: dict = field(default_factory=dict)
    outbox: Outbox | None = None
    memory: MemoryStore | None = None
    cache: dict = field(default_factory=dict)       # this request: user_text, question, session_calls, sources; the MCP schemas
    shared: dict = field(default_factory=dict)      # the retriever and other heavy objects, created once
    http: httpx.AsyncClient | None = None           # one client of the process (Open-Meteo)
    search_queue: SearchQueue = field(default_factory=SearchQueue)

    def for_request(self) -> "ToolContext":
        """A context of one request: its own cache (what the user said, the sources of the check of numbers), the
        heavy objects, the client and the queue shared. Two requests of one user at once do not see each other."""
        return replace(self, cache={k: v for k, v in self.cache.items() if k not in REQUEST_KEYS})


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Result(BaseModel):
    model_config = ConfigDict(extra="allow")


# ---------------------------------------------------------------- search_bulletins

SOURCES = Literal["JRC", "Ukrhydrometcenter", "State", "Odesa"]


class SearchArgs(Args):
    query: str = Field(min_length=2, max_length=300)
    year: int | None = Field(default=None, ge=2015, le=2030)
    month: int | None = Field(default=None, ge=1, le=12)
    decade: int | None = Field(default=None, ge=1, le=3)
    source: SOURCES | None = None
    k: int = Field(default=5, ge=1, le=8)


class SearchHit(Result):
    doc_id: str
    title: str
    period: str
    section: str
    score: float
    text: str
    warning: str | None = None      # code: the text holds an instruction for an assistant (overlay.INJECTION)


class SearchResult(Result):
    best_score: float
    below_threshold: bool
    results: list[SearchHit]
    conflicts: list[dict] = []      # code: two versions of one rule among the results (overlay.conflicts)


async def search_bulletins(args: SearchArgs, ctx: ToolContext) -> dict:
    """In a thread, one search at a time (SearchQueue). A missing index stops a command of the terminal with
    SystemExit; in a server it is an error of the tool, not the end of the process."""
    t0 = time.perf_counter()

    def timed(args_, ctx_):
        # the stages of this call for the trace (executor -> rec["stages"]): the wait in the queue, then the search
        ctx_.cache["tool_stages"] = {"queue_ms": round((time.perf_counter() - t0) * 1000)}
        return search_bulletins_sync(args_, ctx_)

    try:
        return await ctx.search_queue.run(timed, args, ctx)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None


def load_search(shared: dict) -> None:
    """The retriever (BM25, the embeddings, the reranker) and the settings of the context, into `shared`: once per
    process (the API warms it up at the start, the terminal on the first search)."""
    from ..rag.answer import settings as answer_settings
    from ..rag.search import Retriever

    if "retriever" not in shared:
        shared["answer_cfg"] = answer_settings()
        shared["retriever"] = Retriever()


def search_bulletins_sync(args: SearchArgs, ctx: ToolContext) -> dict:
    from ..rag.answer import Answerer, probability
    from ..rag.filters import Filters, from_question
    from ..rag.search import Hit
    from . import overlay

    load_search(ctx.shared)                        # once, by the first search (one at a time: no race)
    cfg = ctx.shared["answer_cfg"]
    explicit = Filters(year=args.year, month=args.month, decade=args.decade, source=args.source)
    flt = explicit if explicit.active() else from_question(args.query)
    retriever = ctx.shared["retriever"]
    if hasattr(retriever, "timings_start"):
        retriever.timings_start()
    hits = retriever.search(args.query, k=cfg["retrieve_k"], method="hybrid_rerank", flt=flt)
    extra = [Hit(c, 0.0, {"overlay": 1}) for c, _ in overlay.candidates(flt)]   # the same reranker scores them
    hits = sorted(hits + (retriever.rerank(args.query, extra, len(extra)) if extra else []), key=lambda h: -h.score)
    if hasattr(retriever, "timings"):
        ctx.cache.setdefault("tool_stages", {}).update(retriever.timings())
    best = max((probability(h.score) for h in hits), default=0.0)
    chosen, _ = Answerer.select_context(SimpleNamespace(cfg=cfg), hits, args.k)
    results = []
    for h in chosen:
        text = restore_headers(h.chunk.text, h.chunk.doc_id)
        results.append({"doc_id": h.chunk.doc_id, "title": h.chunk.title, "period": h.chunk.period,
                        "section": h.chunk.section, "score": round(probability(h.score), 3), "text": text,
                        **({"warning": overlay.WARNING} if overlay.has_injection(text) else {})})
    scores = {h.chunk.doc_id: h.score for h in hits}
    said = f"{args.query} {ctx.cache.get('user_text') or ''}"
    for c in overlay.keyword_docs(said, flt):       # added to the results, not instead of them (overlay.py)
        if c.doc_id not in {r["doc_id"] for r in results}:
            results.append({"doc_id": c.doc_id, "title": c.title, "period": c.period, "section": c.section,
                            "score": round(probability(scores.get(c.doc_id, 0.0)), 3), "text": c.text,
                            **({"warning": overlay.WARNING} if overlay.has_injection(c.text) else {})})
    out = {"best_score": round(best, 3), "below_threshold": best < cfg["threshold"], "results": results}
    found = overlay.conflicts([r["doc_id"] for r in results], ctx.settings.get("today") or None)
    if found:
        out["conflicts"] = found
    return out


# ---------------------------------------------------------------- list_bulletins

class ListArgs(Args):
    source: SOURCES | None = None
    year: int | None = Field(default=None, ge=2015, le=2030)


class Bulletin(Result):
    doc_id: str
    title: str
    source: str
    period: str
    language: str


class BulletinList(Result):
    count: int
    bulletins: list[Bulletin]


def _source_group(source: str) -> str:
    return source.split()[0]


def list_bulletins(args: ListArgs, ctx: ToolContext) -> dict:
    from ..rag.filters import year_span

    rows = [r for r in csv.DictReader((CORPUS / "manifest.csv").open(encoding="utf-8"))
            if r["status"] == "ok" and not r["duplicate_of"]]
    out = []
    for r in rows:
        if args.source and _source_group(r["source"]) != args.source:
            continue
        lo, hi = year_span(r["period"])
        if args.year and not lo <= args.year <= hi:
            continue
        out.append({"doc_id": r["doc_id"], "title": r["title"], "source": r["source"], "period": r["period"],
                    "language": r["language"]})
    return {"count": len(out), "bulletins": out}


# ---------------------------------------------------------------- Open-Meteo

GEOCODING = "https://geocoding-api.open-meteo.com/v1/search"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
FORECAST = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_CACHE = AGENT_CACHE / "open_meteo"
MAX_WEATHER_DAYS = 92


async def _get(url: str, params: dict, timeout: float, cache: bool, client: httpx.AsyncClient | None = None) -> dict:
    """GET with a timeout over the async client of the process (a client of its own only when there is none:
    unit tests); errors as ToolTimeout / ToolHTTPError. Past data (geocoding, archive) is cached on disk: it does
    not change, and repeated task runs do not depend on the network."""
    key = hashlib.sha256(json.dumps([url, params], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    path = OPEN_METEO_CACHE / f"{key}.json"
    if cache and path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    try:
        if client is None:
            async with httpx.AsyncClient() as own:
                r = await own.get(url, params=params, timeout=timeout)
        else:
            r = await client.get(url, params=params, timeout=timeout)
    except httpx.TimeoutException as e:
        raise ToolTimeout(f"{url}: no answer after {timeout} s") from e
    except httpx.TransportError as e:
        raise ToolHTTPError(503, f"{type(e).__name__}: {e}") from e
    if r.status_code != 200:
        reason = ""
        try:
            reason = r.json().get("reason", "")
        except ValueError:
            pass
        raise ToolHTTPError(r.status_code, reason)
    data = r.json()
    if cache:
        OPEN_METEO_CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


class GeocodeArgs(Args):
    name: str = Field(min_length=2, max_length=80)
    country_code: str = Field(default="UA", pattern=r"^[A-Z]{2}$")


class Place(Result):
    name: str
    latitude: float
    longitude: float
    admin1: str | None = None
    country: str | None = None


class GeocodeResult(Result):
    places: list[Place]


async def geocode_place(args: GeocodeArgs, ctx: ToolContext) -> dict:
    data = await _get(GEOCODING, {"name": args.name, "count": 5, "language": "uk", "format": "json",
                                  "countryCode": args.country_code}, ctx.settings.get("tool_timeout", 20), cache=True,
                      client=ctx.http)
    return {"places": [{"name": p["name"], "latitude": p["latitude"], "longitude": p["longitude"],
                        "admin1": p.get("admin1"), "country": p.get("country")} for p in data.get("results", [])]}


class PointArgs(Args):
    latitude: float = Field(ge=44.0, le=53.0)       # Ukraine and around
    longitude: float = Field(ge=22.0, le=41.0)


class WeatherArgs(PointArgs):
    date_from: date
    date_to: date

    @model_validator(mode="after")
    def _period(self):
        if self.date_to < self.date_from:
            raise ValueError("date_to is earlier than date_from")
        if (self.date_to - self.date_from).days + 1 > MAX_WEATHER_DAYS:
            raise ValueError(f"the period is longer than {MAX_WEATHER_DAYS} days: ask for a shorter one")
        return self


class WeatherDay(Result):
    date: str
    precipitation_mm: float | None
    t_mean: float | None
    t_min: float | None
    t_max: float | None
    soil_moisture_0_7: float | None
    soil_moisture_7_28: float | None
    soil_moisture_28_100: float | None


class WeatherResult(Result):
    source: str
    latitude: float
    longitude: float
    date_from: str
    date_to: str
    summary: dict
    days: list[WeatherDay]


SOIL = {"soil_moisture_0_7": "soil_moisture_0_to_7cm", "soil_moisture_7_28": "soil_moisture_7_to_28cm",
        "soil_moisture_28_100": "soil_moisture_28_to_100cm"}


def _mean(values: list) -> float | None:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 3) if values else None


async def get_weather(args: WeatherArgs, ctx: ToolContext) -> dict:
    data = await _get(ARCHIVE, {"latitude": args.latitude, "longitude": args.longitude,
                                "start_date": args.date_from.isoformat(), "end_date": args.date_to.isoformat(),
                                "daily": "precipitation_sum,temperature_2m_mean,temperature_2m_max,temperature_2m_min",
                                "hourly": ",".join(SOIL.values()), "timezone": "Europe/Kyiv"},
                      ctx.settings.get("tool_timeout", 20), cache=True, client=ctx.http)
    daily, hourly = data["daily"], data.get("hourly", {})
    soil_by_day: dict[str, dict[str, list]] = {}
    for i, t in enumerate(hourly.get("time", [])):
        for ours, theirs in SOIL.items():
            soil_by_day.setdefault(t[:10], {}).setdefault(ours, []).append(hourly[theirs][i])
    days = []
    for i, d in enumerate(daily["time"]):
        days.append({"date": d, "precipitation_mm": daily["precipitation_sum"][i],
                     "t_mean": daily["temperature_2m_mean"][i], "t_min": daily["temperature_2m_min"][i],
                     "t_max": daily["temperature_2m_max"][i],
                     **{k: _mean(soil_by_day.get(d, {}).get(k, [])) for k in SOIL}})
    precip = [x["precipitation_mm"] for x in days if x["precipitation_mm"] is not None]
    summary = {"precipitation_sum_mm": round(sum(precip), 1) if precip else None,
               "t_mean": _mean([x["t_mean"] for x in days]),
               "t_min": min((x["t_min"] for x in days if x["t_min"] is not None), default=None),
               "t_max": max((x["t_max"] for x in days if x["t_max"] is not None), default=None),
               **{f"{k}_mean": _mean([x[k] for x in days]) for k in SOIL},
               "soil_moisture_unit": "m³/m³"}
    return {"source": "Open-Meteo archive (ERA5-Land)", "latitude": args.latitude, "longitude": args.longitude,
            "date_from": args.date_from.isoformat(), "date_to": args.date_to.isoformat(),
            "summary": summary, "days": days}


class ForecastArgs(PointArgs):
    days: int = Field(default=3, ge=1, le=7)


class ForecastDay(Result):
    date: str
    precipitation_mm: float | None
    precipitation_probability: float | None
    t_min: float | None
    t_max: float | None


class ForecastResult(Result):
    source: str
    latitude: float
    longitude: float
    days: list[ForecastDay]


async def get_forecast(args: ForecastArgs, ctx: ToolContext) -> dict:
    data = await _get(FORECAST, {"latitude": args.latitude, "longitude": args.longitude,
                                 "daily": "precipitation_sum,precipitation_probability_max,"
                                          "temperature_2m_min,temperature_2m_max",
                                 "forecast_days": args.days, "timezone": "Europe/Kyiv"},
                      ctx.settings.get("tool_timeout", 20), cache=False, client=ctx.http)
    d = data["daily"]
    return {"source": "Open-Meteo forecast", "latitude": args.latitude, "longitude": args.longitude,
            "days": [{"date": t, "precipitation_mm": d["precipitation_sum"][i],
                      "precipitation_probability": d["precipitation_probability_max"][i],
                      "t_min": d["temperature_2m_min"][i], "t_max": d["temperature_2m_max"][i]}
                     for i, t in enumerate(d["time"])]}


# ---------------------------------------------------------------- send_report (side effect)

class ReportArgs(Args):
    recipient: str = Field(max_length=80)   # empty: needs_input in the executor (FROM_USER)
    about: str = Field(min_length=2, max_length=60)
    metric: str | None = Field(default=None, max_length=40)
    date_from: date
    date_to: date
    subject: str = Field(min_length=3, max_length=120)
    body: str = Field(min_length=10, max_length=2000)

    @field_validator("recipient")
    @classmethod
    def _allowed(cls, v: str) -> str:
        v = v.strip().lower()
        allowed = allowed_recipients()
        if v not in allowed:
            raise ValueError(f"{v} is not an allowed recipient; allowed: {', '.join(allowed)}")
        return v

    @model_validator(mode="after")
    def _period(self):
        if self.date_to < self.date_from:
            raise ValueError("date_to is earlier than date_from")
        return self

    def key(self, user: str) -> str:
        return idempotency_key(user, self.recipient, self.about, self.metric, self.date_from.isoformat(),
                               self.date_to.isoformat())


class ReportResult(Result):
    status: Literal["sent", "already_sent"]
    id: str
    recipient: str
    created_at: str


def send_report(args: ReportArgs, ctx: ToolContext) -> dict:
    row = ctx.outbox.send(args.key(ctx.user), user=ctx.user, recipient=args.recipient, about=args.about,
                          metric=args.metric, date_from=args.date_from.isoformat(),
                          date_to=args.date_to.isoformat(), subject=args.subject, body=args.body)
    return {"status": row["status"], "id": row["id"], "recipient": row["recipient"], "created_at": row["created_at"]}


def existing_report(args: ReportArgs, ctx: ToolContext) -> dict | None:
    """The row this request would create, if it is already in the outbox (checked before asking a person)."""
    row = ctx.outbox.find(args.key(ctx.user))
    return {"status": "already_sent", "id": row["id"], "recipient": row["recipient"],
            "created_at": row["created_at"]} if row else None


# ---------------------------------------------------------------- remember (long-term memory, step 3)

class RememberArgs(Args):
    key: Literal["unit", "layer", "region"]
    value: str = Field(min_length=1, max_length=60)


class RememberResult(Result):
    status: Literal["saved"]
    key: str
    value: str
    previous: str | None


def remember(args: RememberArgs, ctx: ToolContext) -> dict:
    """A fact the user told about themselves; memory.normalize checks it (a refusal goes back as invalid_args)."""
    try:
        r = ctx.memory.remember(ctx.user, args.key, args.value)
    except MemoryError_ as e:
        raise InvalidArgs(f"memory does not store it: {e}") from e
    return {"status": "saved", **r}


# ---------------------------------------------------------------- the registry

ARGS = {"search_bulletins": SearchArgs, "list_bulletins": ListArgs, "geocode_place": GeocodeArgs,
        "get_weather": WeatherArgs, "get_forecast": ForecastArgs, "send_report": ReportArgs, "remember": RememberArgs}
RESULTS = {"search_bulletins": SearchResult, "list_bulletins": BulletinList, "geocode_place": GeocodeResult,
           "get_weather": WeatherResult, "get_forecast": ForecastResult, "send_report": ReportResult,
           "remember": RememberResult}
FUNCS = {"search_bulletins": search_bulletins, "list_bulletins": list_bulletins, "geocode_place": geocode_place,
         "get_weather": get_weather, "get_forecast": get_forecast, "send_report": send_report, "remember": remember}
SIDE_EFFECTS = {"send_report"}
# arguments of a side effect that only the user may give: the agent asks for them, never guesses
FROM_USER = {"send_report": ("recipient",)}              # change something outside the conversation: confirmed, never retried
MAIN_FIELD = {"search_bulletins": "results", "list_bulletins": "bulletins", "geocode_place": "places",
              "get_weather": "summary", "get_forecast": "days", "send_report": "id", "remember": "value",
              "list_fields": "fields", "get_field_metric": "value", "get_group_metric": "value",
              "get_bulletin_facts": "bulletins"}   # what FAULTS=schema breaks (the last four: MCP tools)
