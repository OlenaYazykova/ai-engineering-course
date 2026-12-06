"""The data of the interface (the course project): the map and the chart of the fields, the monitoring of the analyst.

    GET /api/map                      the contours of the fields of the key (+ the open-data fields around them, the
                                      oblasts): data/map/*.geojson, made by `make map-fields`
    GET /api/fields/values            the value, the norm and the deviation of every field of the key for a decade, a
                                      month or a period (date_from, date_to) of one year
    GET /api/fields/{id}/series       one field over a season, by decade: the value, the norm and its band
    GET /api/monitor/series           the signals minute by minute (the sparklines)             monitor users only
    GET /api/dont-know                the requests with the outcome "don't know", masked        monitor users only
    GET /api/traces/{trace_id}        one request of the log: its stages, tokens, cost          monitor users only

The numbers are those of the agent: the value, the norm (the same days of the other years 2018-2025 that have data)
and the deviation come from agro/mcp_server/fielddata.py, the function of the tool get_field_metric, with the
clusters of the user of the key; a field of another cluster is 403 with the text of the MCP server. The monitoring
reads logs/requests.jsonl and the counters of observe.py: it shows the masked questions of every user, so only the
users of config.toml [api] monitor_users (director: the analyst of the interface) get it.
"""

import asyncio
import calendar
import hashlib
import json
import os
from datetime import date
from functools import lru_cache
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from ..agent.settings import AGENT_DATA
from ..common.settings import ROOT
from ..mcp_server import fielddata as fd
from ..mcp_server.db import DB, METRICS
from . import observe
from .config import Client
from .deps import get_client, get_runtime

router = APIRouter()
MAP_DIR = ROOT / "data" / "map"
Metric = Literal[tuple(METRICS)]
SEASON = range(1, 37)           # the decades of the chart of a field: the whole year (the map opens on the last decade)
DONT_KNOW_REASONS = {"withdrawn": "відповідь знята перевірками коду",
                     "below_threshold": "у бюлетенях немає (усі знайдені фрагменти нижче порогу пошуку)"}


# ------------------------------------------------------------------------------------------- the field data
def db_path() -> str:
    return os.getenv("AGRO_DB", str(DB))


@lru_cache(maxsize=1)
def fields_meta() -> dict[str, dict]:
    db = fd.connect(db_path())
    try:
        return fd.fields_of(db)
    finally:
        db.close()


def decade_window(year: int, decade: int) -> tuple[date, date]:
    """The decade 1..36 of a year: the 1-st, 11-th and 21-st day of a month to the 10-th, 20-th and the last day."""
    month, part = (decade - 1) // 3 + 1, (decade - 1) % 3
    last = calendar.monthrange(year, month)[1] if part == 2 else (10, 20)[part]
    return date(year, month, part * 10 + 1), date(year, month, last)


def mine(client: Client) -> list[str]:
    return [i for i, f in fields_meta().items() if f["cluster"] in client.clusters]


def month_window(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _values(client: Client, metric: str, a: date, b: date) -> dict:
    db, fields, allowed = fd.connect(db_path()), fields_meta(), set(client.clusters)
    out = []
    try:
        for fid in mine(client):
            try:
                m = fd.field_metric(db, fields, fid, metric, a, b, allowed, client.user)
                out.append({k: m[k] for k in ("field_id", "value", "norm", "norm_years", "deviation_pct", "culture")})
            except fd.FieldError as e:
                if e.status != 404:
                    raise
                out.append({"field_id": fid, "value": None, "norm": None, "norm_years": 0, "deviation_pct": None,
                            "culture": None})
    finally:
        db.close()
    k = fd.kind(metric)
    return {"metric": metric, "date_from": str(a), "date_to": str(b), "unit": fd.UNITS[k], "source": fd.SOURCES[k],
            "fields": out}


def _series(client: Client, field_id: str, metric: str, year: int) -> dict:
    db, fields, allowed = fd.connect(db_path()), fields_meta(), set(client.clusters)
    try:
        fd.check_field(fields, field_id, allowed, client.user)
        points = []
        for d in SEASON:
            a, b = decade_window(year, d)
            years = fd.norm_by_year(db, metric, [field_id], year, a.isoformat()[5:], b.isoformat()[5:])
            try:
                m = fd.field_metric(db, fields, field_id, metric, a, b, allowed, client.user)
            except fd.FieldError as e:
                if e.status != 404:
                    raise
                m = {"value": None, "norm": fd.rounded(fd.norm(db, metric, [field_id], year, a.isoformat()[5:],
                                                                b.isoformat()[5:])[0]),
                     "norm_years": len(years), "deviation_pct": None, "culture": None}
            points.append({"decade": d, "date_from": str(a), "date_to": str(b), "value": m["value"],
                           "norm": m["norm"], "norm_years": m["norm_years"], "deviation_pct": m["deviation_pct"],
                           "norm_min": fd.rounded(min((v for _, v in years), default=None)),
                           "norm_max": fd.rounded(max((v for _, v in years), default=None)),
                           "culture": m["culture"]})
        crop = fd.main_crop(db, field_id, year)
    finally:
        db.close()
    k = fd.kind(metric)
    return {"field_id": field_id, "metric": metric, "year": year, "crop": crop, "unit": fd.UNITS[k],
            "source": fd.SOURCES[k], "norm_rule": f"the same days of the other years {fd.NORM_YEARS.start}-"
                                                  f"{fd.NORM_YEARS.stop - 1} that have data", "points": points}


def http_error(e: fd.FieldError) -> HTTPException:
    return HTTPException(status_code=e.status, detail=e.text)


@router.get("/api/fields/values", responses={401: {}, 422: {}})
async def field_values(metric: Metric = "lai", year: int | None = Query(None, ge=2018, le=2026),
                       decade: int | None = Query(None, ge=1, le=36), month: int | None = Query(None, ge=1, le=12),
                       date_from: date | None = None, date_to: date | None = None,
                       client: Client = Depends(get_client)):
    """The colour of every field of the map: the deviation from its norm, the function of the agent. The period is
    a decade (year + decade), a month (year + month) or the period of a tool call (date_from + date_to, one year)."""
    if year is not None and decade is not None and month is None and date_from is None and date_to is None:
        a, b = decade_window(year, decade)
    elif year is not None and month is not None and decade is None and date_from is None and date_to is None:
        a, b = month_window(year, month)
    elif date_from is not None and date_to is not None and year is None and decade is None and month is None:
        a, b = date_from, date_to
    else:
        raise HTTPException(status_code=422, detail="the period: year + decade, year + month or date_from + date_to")
    try:
        return await asyncio.to_thread(_values, client, metric, a, b)
    except fd.FieldError as e:
        raise http_error(e) from None


@router.get("/api/fields/{field_id}/series", responses={401: {}, 403: {}, 404: {}, 422: {}})
async def field_series(field_id: str, metric: Metric = "lai", year: int = Query(ge=2018, le=2026),
                       client: Client = Depends(get_client)):
    """The chart of a field: a value, the norm and its band (min-max of the years of the norm) for every decade."""
    if not (len(field_id) == 5 and field_id.startswith("F-") and field_id[2:].isdigit()):
        raise HTTPException(status_code=422, detail="field_id: F-NNN")
    try:
        return await asyncio.to_thread(_series, client, field_id, metric, year)
    except fd.FieldError as e:
        raise http_error(e) from None


# ------------------------------------------------------------------------------------------- the map
@lru_cache(maxsize=4)
def _layer(name: str) -> dict | None:
    p = MAP_DIR / f"{name}.geojson"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _only(layer: dict | None, ids: set[str], prop: str) -> dict:
    feats = [f for f in (layer or {}).get("features", []) if f.get("properties", {}).get(prop) in ids]
    return {"type": "FeatureCollection", "features": feats}


@router.get("/api/map", responses={401: {}})
async def field_map(client: Client = Depends(get_client)):
    """The contours of the fields of the key and the open-data fields around them (a field of another cluster and
    its neighbours are not sent), the oblasts. The contours are from an open data set, the link to a field is
    conventional: no geometry of the company."""
    ids = set(mine(client))
    fields, around, oblasts = _layer("fields"), _layer("neighbors"), _layer("oblasts")
    return {"fields": _only(fields, ids, "field_id"), "neighbors": _only(around, ids, "near"), "latest": latest(),
            "oblasts": oblasts or {"type": "FeatureCollection", "features": []},
            "meta": {f: {k: fields_meta()[f][k] for k in ("cluster", "unit", "region", "district")} for f in sorted(ids)},
            "ready": fields is not None,
            "attribution": "Контури з відкритого набору, прив'язка до полів умовна · NASA Harvest "
                           "(Sadeh et al. 2025), CC BY 4.0 · межі OCHA / ДНВП «Картографія», CC BY 3.0 IGO"}


@lru_cache(maxsize=1)
def latest() -> dict[str, str]:
    """The last day with data of every metric of the map: the default decade of the page."""
    db = fd.connect(db_path())
    try:
        out = {m: db.execute(f"SELECT MAX(date) FROM daily WHERE {METRICS[m][0]} IS NOT NULL").fetchone()[0]
               for m in METRICS if m != "ndvi"}
        out["ndvi"] = db.execute("SELECT MAX(date) FROM ndvi").fetchone()[0]
        return out
    finally:
        db.close()


# ------------------------------------------------------------------------------------------- the monitoring
def require_monitor(client: Client = Depends(get_client), rt=Depends(get_runtime)) -> Client:
    if client.user not in rt.settings.monitor_users:
        raise HTTPException(status_code=403, detail="Моніторинг доступний лише користувачам "
                                                    f"{', '.join(rt.settings.monitor_users)}")
    return client


def read_log(limit: int = 5000) -> list[dict]:
    """The last `limit` lines of logs/requests.jsonl, newest first (a broken line is skipped)."""
    p = observe.log_dir() / "requests.jsonl"
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8").splitlines()[-limit:]
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return out


@lru_cache(maxsize=1)
def user_names() -> dict[str, str]:
    """The names of the users for the screen (data/agent/users.json): the log keeps the technical id."""
    return {u: v["name"] for u, v in json.loads((AGENT_DATA / "users.json").read_text(encoding="utf-8")).items()}


def reason_of(rec: dict) -> str:
    """Why "don't know", from the flags of the code only (observe.outcome): the checks withdrew the answer, or every
    search was below the threshold and no data tool answered."""
    withdrawn = (rec.get("guards") or {}).get("checks_of_the_answer") == "withdrawn"
    return DONT_KNOW_REASONS["withdrawn" if withdrawn else "below_threshold"]


@router.get("/api/dont-know", responses={401: {}, 403: {}})
async def dont_know(hours: int = Query(24, ge=1, le=168), limit: int = Query(50, ge=1, le=200),
                    client: Client = Depends(require_monitor), rt=Depends(get_runtime)):
    """The requests answered "don't know": for the analyst to look at their traces. Masked text only."""
    since = observe.clock() - hours * 3600
    names = user_names() | {c.user: c.name for c in rt.settings.keys.values()}
    out = []
    for rec in await asyncio.to_thread(read_log):
        if rec.get("outcome") != "dont_know" or str(rec.get("model", "")).startswith("fake/"):
            continue                    # the fake model of the smoke test is not the work of the product
        t = observe.epoch_of(rec.get("time", ""))
        if t is None or t < since:
            continue
        out.append({"time": rec["time"], "trace_id": rec["trace_id"], "user": rec.get("user"),
                    "name": names.get(rec.get("user"), rec.get("user")), "question": rec.get("question", ""),
                    "reason": reason_of(rec)})
        if len(out) >= limit:
            break
    return {"hours": hours, "items": out}


def langfuse_id(trace_id: str) -> str:
    """The id of the request in Langfuse: langfuse_live.py exports it with Langfuse.create_trace_id(seed=trace_id),
    sha256 of the seed, first 16 bytes (the same here without importing the SDK)."""
    return hashlib.sha256(trace_id.encode("utf-8")).digest()[:16].hex()


@router.get("/api/traces/{trace_id}", responses={401: {}, 403: {}, 404: {}})
async def trace(trace_id: str, client: Client = Depends(require_monitor)):
    """One request of the log: the calls of the model and of the tools in their order, the guards, tokens, cost."""
    if not (len(trace_id) == 32 and all(c in "0123456789abcdef" for c in trace_id)):
        raise HTTPException(status_code=422, detail="trace_id: 32 hex")
    for rec in await asyncio.to_thread(read_log, 20000):
        if rec.get("trace_id") == trace_id:
            host, project = os.getenv("LANGFUSE_HOST", "https://cloud.langfuse.com"), os.getenv("LANGFUSE_PROJECT_ID")
            return rec | {"stages": stages_of(rec), "name": user_names().get(rec.get("user"), rec.get("user")),
                          "langfuse_url": f"{host.rstrip('/')}/project/{project}/traces/{langfuse_id(trace_id)}" if project else None}
    raise HTTPException(status_code=404, detail="Немає такого запиту в журналі")


def stages_of(rec: dict) -> list[dict]:
    """The waterfall: the input guard (a mark), every call of the model followed by the tools it asked for, the
    output guard and the checks of the answer (marks: the log has no time of the guards)."""
    out = [{"kind": "guard", "name": "guard вхід", "ms": None,
            "status": ((rec.get("guards") or {}).get("input") or {}).get("decision", "pass")}]
    if rec.get("cached"):
        return out + [{"kind": "cache", "name": "кеш · відповідь", "ms": None, "status": "hit"}]
    tools = rec.get("tools") or []
    for call in rec.get("model_calls") or []:
        out.append({"kind": "model", "name": f"модель · крок {call['n']}", "ms": call.get("ms"),
                    "status": "ok", "tokens_in": call.get("tokens_in"), "tokens_out": call.get("tokens_out")})
        for t in tools:
            if t.get("step") == call["n"]:
                kind = "search" if t.get("name") == "search_bulletins" else \
                    "mcp" if t.get("transport") == "mcp" else "tool"
                out.append({"kind": kind, "name": t.get("name"), "ms": t.get("ms"), "status": t.get("status")})
    g = rec.get("guards") or {}
    out.append({"kind": "guard", "name": "guard вихід", "ms": None, "status": (g.get("output") or {}).get("action", "pass")})
    out.append({"kind": "guard", "name": "перевірки коду", "ms": None, "status": g.get("checks_of_the_answer", "passed")})
    return out


@router.get("/api/monitor/series", responses={401: {}, 403: {}})
async def monitor_series(minutes: int = Query(60, ge=5, le=120), client: Client = Depends(require_monitor),
                         rt=Depends(get_runtime)):
    """The sparklines: every minute of the window, oldest first, with the thresholds the system has."""
    return {"minutes": minutes, "points": await observe.series(rt.store.r, minutes),
            "thresholds": {"provider_error_rate": observe.ALERT["threshold"], "latency_p95_target_s": 10,
                           "budget_usd_per_day": rt.settings.budget_usd_per_day}}
