"""The API of the agro analyst (homework 4, step 1): FastAPI over the agent of homework 3.

    uvicorn agro.api.main:app --port 8000          # make serve; docker compose up; docs: http://127.0.0.1:8000/docs

    POST /api/ask              a question -> the answer as JSON (sources, limits used, a side effect waiting)
    POST /api/ask/stream       the same as Server-Sent Events: the stages as they happen, the answer after its checks
    POST /api/batch            up to 10 questions in the background -> 202 + job_id
    GET  /api/jobs/{id}        the state of a job (also GET /jobs/{id})
    GET  /api/approvals        the side effects waiting for this key; POST /api/approvals/{id} {"approve": true}
    GET  /api/memory           what the agent remembers about the user; DELETE forgets it
    POST /api/feedback         👍 / 👎 / a correction: a rule for the next answers
    GET  /api/me               the user of the key, its clusters, the limit and the budget used
    GET  /api/health           Redis, the index, the MCP servers, the model
    GET  /api/stats            the four golden signals and the cost of the last 5 (or ?minutes=60) minutes
    GET  /api/alerts           the rule of the alert, its state and its events; GET /metrics: Prometheus text
    GET  /api/map, /api/fields/values, /api/fields/{id}/series      the map and the chart of the fields (fields.py)
    GET  /api/monitor/series, /api/dont-know, /api/traces/{id}      the monitoring of the analyst (fields.py)
    GET  /                     the interface: agro/api/ui/ (index.html, app.css, app.js), served from /ui
Every response has the header X-Trace-Id: the id of the request in logs/requests.jsonl (and in Langfuse).

Created once in the lifespan: the client of the model (async), one HTTP client, Redis, one agent per user of
API_KEYS (each with its MCP server), the retriever shared by them. Endpoints get them through Depends (deps.py).
A job that was running when the server stopped is marked `interrupted` at the next start (BackgroundTasks run in
the process: nobody finishes them after a restart; README, "Background jobs").
"""

import asyncio
import hashlib
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

import httpx
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from fastapi.sse import EventSourceResponse, format_sse_event

from ..agent import pii
from ..agent.tools import SearchQueue
from ..common.settings import ROOT
from . import config, failover, fields, observe, service
from .deps import get_agent, get_agents, get_client, get_llm, get_runtime
from .schemas import (Approval, ApprovalDecision, AskRequest, AskResponse, BatchRequest, FeedbackRequest,
                      FeedbackResponse, Health, JobAccepted, JobStatus, Me, Memory)
from .store import Store, seconds_to_midnight, utc_now

log = logging.getLogger("agro.api")
log.addFilter(pii.LogFilter())                      # what a user wrote may reach a log line: masked there too
RETRY_MODEL = 30            # seconds: Retry-After when the model is down


@dataclass
class Runtime:
    settings: config.ApiSettings
    store: Store
    llm: object
    http: httpx.AsyncClient | None = None
    agents: dict = field(default_factory=dict)
    shared: dict = field(default_factory=dict)
    search_queue: SearchQueue = field(default_factory=SearchQueue)
    index: str = "starting"
    index_version: str = ""
    redis: object = None
    tasks: list = field(default_factory=list)
    started: float = field(default_factory=time.monotonic)
    ready_seconds: float | None = None       # from the start of the process to a warm search (index + models)
    langfuse: object = None                  # a client of Langfuse when its keys are set (observe.py), else None
    fallback_llm: object = None              # the fallback model (failover.py), None = an honest 503 after the primary
    breaker: object = None                   # the circuit breaker of the primary model, in Redis


def index_version() -> str:
    """The chunks of the index and the overlay corpus: a new index or a changed document is a new key of the cache."""
    from ..agent.settings import AGENT_DATA  # noqa: F401  (the data dir is created by the settings)
    from ..rag.chunking import chunk_file

    h = hashlib.sha256(chunk_file("structural").read_bytes())
    for p in sorted((ROOT / "data" / "agent_corpus").glob("*.md")):
        h.update(p.read_bytes())
    return h.hexdigest()[:12]


async def prepare_search(rt: Runtime) -> None:
    """The index (built if missing: minutes on the first start) and the models of the search, in the background:
    /api/health says `building` / `loading` until it is `ready`."""
    from ..agent.tools import load_search
    from ..rag.search import configured, ensure_index

    try:
        rt.index = "building"
        await asyncio.to_thread(ensure_index, "structural", configured().get("embedding", "e5"))
        rt.index = "loading"
        await rt.search_queue.run(load_search, rt.shared)
        rt.index = "ready"
        rt.ready_seconds = round(time.monotonic() - rt.started, 1)
        log.info("search ready in %.1f s from the start", rt.ready_seconds)
    except BaseException as e:          # noqa: BLE001 - SystemExit of a missing model, too: the server stays up
        rt.index = f"error: {type(e).__name__}: {e}"
        log.error("the search is not ready: %s", rt.index)
        if isinstance(e, asyncio.CancelledError):
            raise


INTERRUPTED = ("the server restarted while the job was waiting or running; send the batch again (repeated "
               "questions come from the cache)")


async def mark_interrupted(store: Store) -> list[str]:
    """At the start: a job left `queued` or `running` by the last process will never finish (BackgroundTasks lived
    in that process). It is marked `interrupted`, so the client knows it must send the batch again."""
    ids = []
    for job in await store.jobs_unfinished():
        job.update(status="interrupted", error=INTERRUPTED)
        await store.job_set(job)
        log.warning("job %s interrupted by the restart", job["job_id"])
        ids.append(job["job_id"])
    return ids


async def start_runtime(s: config.ApiSettings) -> Runtime:
    from ..agent.agent import Agent
    from ..agent.llm import LLM
    from ..agent.settings import models as agent_models, settings as agent_settings
    from ..mcp_server.db import DB, build

    if s.fake_redis:
        import fakeredis
        redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    else:
        import redis.asyncio as aioredis
        redis = aioredis.from_url(s.redis_url, decode_responses=True)
    await redis.ping()
    cfg = agent_settings()
    models = agent_models()
    if s.fake_llm:
        from .fake import FakeLLM
        llm = FakeLLM()
        fallback = FakeLLM("fake/fallback") if s.fallback_model else None
        log.warning("AGRO_FAKE_LLM=1: THE MODEL IS A FAKE (smoke test only), NOT THE PRODUCT")
    else:
        llm = LLM(cfg["model_cfg"])
        fallback = LLM(models[s.fallback_model]) if s.fallback_model else None
    rt = Runtime(settings=s, store=Store(redis, s), llm=llm, http=httpx.AsyncClient(), redis=redis,
                 search_queue=SearchQueue(s.search_slots), index_version=index_version(),
                 langfuse=observe.open_langfuse(), fallback_llm=fallback,
                 breaker=failover.Breaker(redis, s.breaker_failures, s.breaker_window, s.breaker_open_seconds))
    log.info("traces: %s/requests.jsonl%s", observe.log_dir(), " and Langfuse" if rt.langfuse else "")
    await mark_interrupted(rt.store)
    if not DB.exists():
        await asyncio.to_thread(build)
    for user in sorted({c.user for c in s.keys.values()}):
        rt.agents[user] = await Agent.open(user=user, cfg=cfg, llm=llm, http=rt.http, shared=rt.shared,
                                           search_queue=rt.search_queue)
    if s.fake_llm:
        rt.index = "skipped (fake model)"
    else:
        rt.tasks.append(asyncio.create_task(prepare_search(rt)))
    return rt


async def stop_runtime(rt: Runtime) -> None:
    for t in list(rt.tasks):
        t.cancel()
    if rt.langfuse is not None:
        await asyncio.to_thread(rt.langfuse.flush)
    for agent in rt.agents.values():
        await agent.aclose()
    await rt.llm.aclose()
    if rt.fallback_llm is not None:
        await rt.fallback_llm.aclose()
    if rt.http:
        await rt.http.aclose()
    if rt.redis is not None:
        await rt.redis.aclose()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if getattr(app.state, "rt", None) is not None:     # the tests give their own runtime (fakeredis, fake model)
        yield
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    for handler in logging.getLogger().handlers:
        handler.addFilter(pii.LogFilter())
    load_dotenv(ROOT / ".env")
    s = config.load()
    if not s.keys:
        raise SystemExit("API_KEYS is empty: copy .env.example to .env and set the keys")
    app.state.rt = await start_runtime(s)
    try:
        yield
    finally:
        await stop_runtime(app.state.rt)


app = FastAPI(title="Agro-analyst API", version="4.0",
              description="Агент агроаналітика (ДЗ 3) за API: JSON, SSE, кеш і ліміти в Redis, фонові задачі.",
              lifespan=lifespan)
NOT_COUNTED = ("/api/stats", "/api/alerts", "/api/health", "/metrics")


class TraceId:
    """Every request gets a trace id (request.state.trace_id) and every response its header X-Trace-Id; the status
    of an answer of the API is counted for the metrics (429 of the limit / of the budget, 4xx, 5xx). Plain ASGI, not
    BaseHTTPMiddleware: the stream and the disconnect of its client pass through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        trace_id = uuid.uuid4().hex
        scope.setdefault("state", {})["trace_id"] = trace_id

        async def send_with_id(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if "x-trace-id" not in headers:
                    headers["X-Trace-Id"] = trace_id
                rt = getattr(scope["app"].state, "rt", None)
                if rt is not None and scope["path"].startswith("/api/") and scope["path"] not in NOT_COUNTED:
                    try:
                        await observe.count_http(rt.store.r, message["status"], headers.get("x-limit"))
                    except Exception:            # noqa: BLE001 - a metric never fails a response
                        log.exception("metrics of a response")
            await send(message)

        await self.app(scope, receive, send_with_id)


app.add_middleware(TraceId)
app.include_router(fields.router)          # the map, the chart of a field, the monitoring of the interface
UI = ROOT / "agro" / "api" / "ui"
app.mount("/ui", StaticFiles(directory=UI), name="ui")         # the page: plain HTML, CSS and JavaScript, no CDN


@app.get("/", include_in_schema=False)
async def page():
    """The interface (course project): the agent, the map of the fields, the monitoring; data through /api/..."""
    return FileResponse(UI / "index.html")



def trace_id_of(request: Request) -> str:
    return getattr(request.state, "trace_id", None) or uuid.uuid4().hex


from redis.exceptions import ConnectionError as RedisConnectionError, TimeoutError as RedisTimeoutError  # noqa: E402

RETRY_REDIS = 10


@app.exception_handler(RedisConnectionError)
@app.exception_handler(RedisTimeoutError)
async def redis_down(request: Request, exc: Exception):
    """Redis is down: no cache, no rate limit, no budget can be checked, so no request runs (fail closed: an
    unchecked request could spend past the budget); 503 with the reason and Retry-After, never a 500.
    /api/health says `redis: error ...`."""
    log.error("Redis is down (%s): 503 for %s", type(exc).__name__, request.url.path)
    return JSONResponse(status_code=503, headers={"Retry-After": str(RETRY_REDIS)},
                        content={"detail": "Сховище сервісу (Redis) недоступне: ліміти й бюджет не можна перевірити. "
                                           "Спробуйте за хвилину.", "trace_id": trace_id_of(request)})


@app.exception_handler(Exception)
async def internal_error(request: Request, exc: Exception):
    """An unexpected error: 500 without the details of the exception (they are in the log, by trace id)."""
    trace_id = trace_id_of(request)
    log.exception("internal error %s on %s", trace_id, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Внутрішня помилка сервера", "trace_id": trace_id})


# ------------------------------------------------------------------------------------------- admission
async def admit(rt: Runtime, client, agent):
    """The rate limit, then the budget of the day: both 429 with Retry-After. A request that passed reserved the
    most it may cost (max_usd of the agent); settle() turns the reservation into the real cost."""
    count, retry = await rt.store.count_request(client.key_id)
    if count > rt.settings.rate_per_minute:
        raise HTTPException(status_code=429, headers={"Retry-After": str(retry), "X-Limit": "rate"},
                            detail=f"Ліміт {rt.settings.rate_per_minute} запитів за хвилину для цього ключа")
    res = await rt.store.reserve(client.key_id, float(agent.cfg["max_usd"]))
    if res is None:
        raise HTTPException(status_code=429, headers={"Retry-After": str(seconds_to_midnight()), "X-Limit": "budget"},
                            detail=f"Бюджет ${rt.settings.budget_usd_per_day:.2f} на добу для цього ключа вичерпано")
    return res


def spent(resp: dict | None, trace: dict | None, reserved: float) -> float:
    if resp is None:
        return reserved                     # failed in the middle: what it may have cost stays counted
    return 0.0 if resp.get("cached") else float((trace or {}).get("usd", 0.0))


BUSY = {"cached": True}                     # the question did not run (its conversation was busy): it cost nothing


def no_cache(request: Request) -> bool:
    """Cache-Control: no-cache: the client wants a fresh answer (the benchmark), not the one of the cache."""
    return "no-cache" in request.headers.get("cache-control", "").lower()


def model_down(resp: dict) -> bool:
    return resp["stop"].startswith("model_error")


# ------------------------------------------------------------------------------------------- ask
@app.post("/api/ask", response_model=AskResponse, responses={401: {}, 409: {}, 422: {}, 429: {}, 503: {}})
async def ask(req: AskRequest, request: Request, client=Depends(get_client), agent=Depends(get_agent),
              llm=Depends(get_llm), rt: Runtime = Depends(get_runtime)):
    res = await admit(rt, client, agent)
    resp = trace = None
    try:
        resp, trace = await service.answer(req.question, client=client, agent=agent, llm=llm, rt=rt,
                                           session_id=req.session_id, use_cache=not no_cache(request),
                                           trace_id=trace_id_of(request))
    except service.SessionBusy:
        resp = BUSY
        raise HTTPException(status_code=409, detail="Попереднє питання цієї розмови ще виконується")
    finally:
        await rt.store.settle(res, spent(resp, trace, res.usd))
    if model_down(resp):
        return JSONResponse(status_code=503, headers={"Retry-After": str(RETRY_MODEL)},
                            content={"detail": resp["answer"], "trace_id": resp["trace_id"]})
    return resp


@app.post("/api/ask/stream", responses={200: {"content": {"text/event-stream": {}}}, 401: {}, 422: {}, 429: {}})
async def ask_stream(req: AskRequest, request: Request, client=Depends(get_client), agent=Depends(get_agent),
                     llm=Depends(get_llm), rt: Runtime = Depends(get_runtime)):
    """Server-Sent Events: `start` (trace_id), `cache`, `step` (a call of the model), `tool_start` / `tool` (a tool
    call), `guard` (the checks of the answer), then `answer` (the checked answer, as in /api/ask) and `done`; on a
    failure `error` instead of a broken stream. The text comes after the checks of the code, never before them."""
    res = await admit(rt, client, agent)            # 429 is a normal answer, before the stream starts
    trace_id = trace_id_of(request)
    queue: asyncio.Queue = asyncio.Queue()
    t0 = time.monotonic()

    async def on_event(event: dict) -> None:
        await queue.put((event["type"], {**event, "t": round(time.monotonic() - t0, 3)}))

    async def work() -> None:
        resp = trace = None
        try:
            resp, trace = await service.answer(req.question, client=client, agent=agent, llm=llm, rt=rt,
                                               session_id=req.session_id, on_event=on_event, trace_id=trace_id,
                                               use_cache=not no_cache(request), kind="stream")
            if model_down(resp):
                await queue.put(("error", {"message": resp["answer"], "retry_after": RETRY_MODEL,
                                           "trace_id": trace_id}))
            else:
                await queue.put(("answer", resp))
                await queue.put(("done", {"trace_id": trace_id, "seconds": round(time.monotonic() - t0, 3),
                                          "usage": resp["usage"], "cached": resp["cached"]}))
        except service.SessionBusy:
            resp = BUSY
            await queue.put(("error", {"message": "Попереднє питання цієї розмови ще виконується",
                                       "trace_id": trace_id}))
        except Exception:                   # noqa: BLE001 - the client gets an event, the log the details
            log.exception("stream %s failed", trace_id)
            await queue.put(("error", {"message": "Внутрішня помилка сервера", "trace_id": trace_id}))
        finally:
            await rt.store.settle(res, spent(resp, trace, res.usd))
            await queue.put(None)

    async def events():
        task = asyncio.create_task(work())
        try:
            yield format_sse_event(event="start", data_str=json.dumps({"trace_id": trace_id}))
            while (item := await queue.get()) is not None:
                kind, data = item
                yield format_sse_event(event=kind, data_str=json.dumps(data, ensure_ascii=False, default=str))
        finally:
            if not task.done():             # the client went away: the agent and its call of the model stop
                log.info("stream %s: the client disconnected, the request is cancelled", trace_id)
                task.cancel()

    return EventSourceResponse(events(), headers={"X-Trace-Id": trace_id, "Cache-Control": "no-cache",
                                                  "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------------------------------- batch jobs
async def run_job(job_id: str, client, agent, llm, rt: Runtime) -> None:
    """The questions of a job one after another, each through the cache and the budget of the key; a failed
    question gets `error` in its result and the job goes on."""
    store = rt.store
    job = await store.job_get(job_id)
    job["status"] = "running"
    await store.job_set(job)
    try:
        for i, q in enumerate(job["questions"]):
            res = await store.reserve(client.key_id, float(agent.cfg["max_usd"]))
            if res is None:
                job["results"][i] |= {"error": "the budget of the day is used up"}
            else:
                resp = trace = None
                try:
                    resp, trace = await service.answer(q, client=client, agent=agent, llm=llm, rt=rt, kind="batch")
                    if model_down(resp):
                        job["results"][i] |= {"error": resp["answer"], "trace_id": resp["trace_id"]}
                    else:
                        job["results"][i] |= {"answer": resp["answer"], "cached": resp["cached"], "stop": resp["stop"],
                                              "trace_id": resp["trace_id"], "usd": resp["usage"]["usd"]}
                except Exception as e:      # noqa: BLE001 - one question failed, the job goes on
                    log.exception("job %s question %d failed", job_id, i)
                    job["results"][i] |= {"error": f"{type(e).__name__}"}
                finally:
                    await store.settle(res, spent(resp, trace, res.usd))
            job["processed"] = i + 1
            await store.job_set(job)
        job["status"] = "done"
    except Exception as e:                  # noqa: BLE001
        log.exception("job %s failed", job_id)
        job.update(status="failed", error=type(e).__name__)
    await store.job_set(job)


@app.post("/api/batch", status_code=202, response_model=JobAccepted, responses={401: {}, 422: {}, 429: {}})
async def batch(req: BatchRequest, background: BackgroundTasks, client=Depends(get_client),
                agent=Depends(get_agent), llm=Depends(get_llm), rt: Runtime = Depends(get_runtime)):
    """202 at once; the questions run after the answer, in this process (BackgroundTasks). A batch of N questions
    counts as N requests of the rate limit when it is accepted (a batch that does not fit in what is left of the minute
    is 429 as a whole); every question reserves its own budget."""
    count, retry = await rt.store.count_request(client.key_id, n=len(req.questions))
    if count > rt.settings.rate_per_minute:
        raise HTTPException(status_code=429, headers={"Retry-After": str(retry), "X-Limit": "rate"},
                            detail=f"Ліміт {rt.settings.rate_per_minute} запитів за хвилину для цього ключа")
    now = utc_now().isoformat(timespec="seconds")
    questions = [pii.masked(q) for q in req.questions]     # a job lives in Redis: its questions and answers keep masks
    job = {"job_id": uuid.uuid4().hex, "key_id": client.key_id, "status": "queued", "processed": 0,
           "total": len(questions), "questions": questions,
           "results": [{"question": q} for q in questions], "created_at": now, "updated_at": now}
    await rt.store.job_set(job)
    background.add_task(run_job, job["job_id"], client, agent, llm, rt)
    return {"job_id": job["job_id"], "status": "queued", "total": job["total"]}


@app.get("/api/jobs/{job_id}", response_model=JobStatus, responses={401: {}, 404: {}})
@app.get("/jobs/{job_id}", response_model=JobStatus, include_in_schema=False)     # the path of the assignment
async def job_status(job_id: str, client=Depends(get_client), rt: Runtime = Depends(get_runtime)):
    job = await rt.store.job_get(job_id)
    if job is None or job["key_id"] != client.key_id:          # another key's job does not exist for this key
        raise HTTPException(status_code=404, detail="Немає такої задачі")
    return {k: v for k, v in job.items() if k not in ("key_id", "questions")}


# ------------------------------------------------------------------------------------------- confirmations
@app.get("/api/approvals", response_model=list[Approval])
async def approvals(client=Depends(get_client), rt: Runtime = Depends(get_runtime)):
    return await rt.store.approvals_of(client.key_id)


@app.post("/api/approvals/{approval_id}", response_model=Approval, responses={401: {}, 404: {}, 422: {}})
async def decide(approval_id: str, body: ApprovalDecision, client=Depends(get_client), agent=Depends(get_agent),
                 rt: Runtime = Depends(get_runtime)):
    """A person confirms or refuses a side effect the agent asked for. Another key's request -> 404. A decided
    request is returned as it is: a second "yes" sends nothing twice (and the outbox has its idempotency key)."""
    a = await rt.store.approval_get(approval_id)
    if a is None or a["key_id"] != client.key_id:
        raise HTTPException(status_code=404, detail="Немає такого запиту на підтвердження")
    if a["status"] == "pending":
        a = await service.decide(a, body.approve, agent)
        await rt.store.approval_set(a)
    return a


# ------------------------------------------------------------------------------------------- memory and feedback
@app.get("/api/memory", response_model=Memory)
async def memory(agent=Depends(get_agent)):
    return {"facts": agent.memory_facts(), "rules": agent.feedback_rules()}


@app.delete("/api/memory", response_model=Memory)
async def forget(agent=Depends(get_agent)):
    await asyncio.to_thread(agent.forget)
    return {"facts": agent.memory_facts(), "rules": agent.feedback_rules()}


@app.post("/api/feedback", response_model=FeedbackResponse)
async def feedback(body: FeedbackRequest, agent=Depends(get_agent)):
    """👎 with a comment or a correction becomes a rule for the next answers (memory.py refuses unsafe ones: no
    rule about confirmations, recipients or access); 👍 is not a rule."""
    if body.rating == "up":
        return {"recorded": False, "rule": None}
    step = {"fix": body.comment} if body.rating == "fix" else {"feedback": "down", "comment": body.comment}
    ok = await asyncio.to_thread(agent.record_feedback, step)
    return {"recorded": ok, "rule": pii.masked(body.comment) if ok else None}


# ------------------------------------------------------------------------------------------- who, health
@app.get("/api/me", response_model=Me)
async def me(client=Depends(get_client), rt: Runtime = Depends(get_runtime)):
    return {"user": client.user, "name": client.name, "clusters": list(client.clusters), "key_id": client.key_id,
            "monitor": client.user in rt.settings.monitor_users,
            "limits": {"rate_per_minute": rt.settings.rate_per_minute,
                       "used_this_minute": await rt.store.requests_this_minute(client.key_id),
                       "budget_usd_per_day": rt.settings.budget_usd_per_day,
                       "used_usd_today": await rt.store.used_today(client.key_id)}}


@app.get("/api/health", response_model=Health)
async def health(rt: Runtime = Depends(get_runtime), agents: dict = Depends(get_agents), llm=Depends(get_llm)):
    try:
        await rt.store.r.ping()
        redis = "ok"
    except Exception as e:                  # noqa: BLE001
        redis = f"error: {type(e).__name__}"
    mcp = {u: ("ok" if a.mcp else f"down: {a.mcp_error}") for u, a in agents.items()}
    ready = redis == "ok" and rt.index in ("ready", "skipped (fake model)") and all(v == "ok" for v in mcp.values())
    starting = rt.index in ("starting", "building", "loading")
    return {"status": "ok" if ready else "starting" if starting and redis == "ok" else "degraded",
            "redis": redis, "index": rt.index, "mcp": mcp, "model": llm.model, "fake_llm": rt.settings.fake_llm,
            "ready_seconds": rt.ready_seconds, "rerank_cache": os.getenv("AGRO_RERANK_CACHE", "1") != "0",
            "fallback_model": getattr(rt.fallback_llm, "model", None),
            "breaker": await rt.breaker.state() if rt.breaker is not None else None,
            "warning": "AGRO_FAKE_LLM=1: the model is a fake, for the smoke test only" if rt.settings.fake_llm else
                       ("the index is being built (the first start: several minutes)" if rt.index == "building"
                        else None)}


# ------------------------------------------------------------------------------------------- observability
@app.get("/api/stats", responses={401: {}, 422: {}})
async def stats(minutes: int = 5, client=Depends(get_client), rt: Runtime = Depends(get_runtime)):
    """The four golden signals (latency, traffic, errors, saturation) and the cost of the last `minutes` (1-120)."""
    if not 1 <= minutes <= 120:
        raise HTTPException(status_code=422, detail="minutes: from 1 to 120")
    return await observe.stats(rt, minutes)


@app.get("/api/alerts", responses={401: {}})
async def alerts(client=Depends(get_client), rt: Runtime = Depends(get_runtime)):
    """The rule of the alert (condition, who, what to do), its state and its last events (fired, resolved)."""
    return await observe.alerts(rt)


@app.get("/metrics", response_class=PlainTextResponse, include_in_schema=False)
async def metrics(rt: Runtime = Depends(get_runtime)):
    """The same signals in the text format of Prometheus (no key: aggregates only, no data of a user)."""
    return PlainTextResponse(await observe.prometheus(rt), media_type="text/plain; version=0.0.4")
