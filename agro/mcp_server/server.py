"""The MCP server of the field data of the company (stage 3, step 2): four read-only tools and one resource.

    AGRO_USER=analyst python -m agro.mcp_server.server      # make mcp-server; the agent starts it itself

The agent connects to it as an MCP client over stdio (agro/agent/mcp_client.py). Never print() here:
stdout belongs to the protocol.

Limits of the server, whatever the model sends:
  * whose data: the user is set by whoever starts the server (env AGRO_USER), not by an argument;
    users.json gives the clusters of every user; a field or a mehzahin of another cluster -> "403: ..." with
    the name of the cluster, so that the agent can say whom to ask (a field that does not exist -> "404: ...");
  * read-only: the SQLite file is opened with mode=ro and PRAGMA query_only; the path comes from the
    environment of the server, never from an argument; only the fixed queries of this file, with parameters;
  * the arguments: field_id ^F-\\d{3}$, metric, region and crop from closed lists, dates within 2018-2026, one
    year, at most 184 days; a district or a mehzahin that is not in the data -> "422: ...".
The descriptions of the tools and of their arguments are not here: prompts/mcp/tools-<version>.json.
"""

import json
import os
import sys
from datetime import date
from typing import Annotated, Literal

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from ..agent.settings import AGENT_DATA
from ..common.settings import ROOT
from . import fielddata as fd
from .db import DB, METRICS
from .fielddata import NOT_A_CROP, SOURCES, UNITS

PROMPTS = ROOT / "prompts" / "mcp"
VERSION = os.getenv("AGRO_MCP_TOOLS", "v1")
DESCRIPTIONS = json.loads((PROMPTS / f"tools-{VERSION}.json").read_text(encoding="utf-8"))
METRICS_OF = {"v3": "v2"}          # tools v3 changed a result, not the description of the data (it is in the system prompt)
METRICS_TEXT = (PROMPTS / f"metrics-{METRICS_OF.get(VERSION, VERSION)}.md").read_text(encoding="utf-8")
USERS = json.loads((AGENT_DATA / "users.json").read_text(encoding="utf-8"))
USER = os.getenv("AGRO_USER", "analyst")
if USER not in USERS:
    sys.exit(f"AGRO_USER={USER!r} is not in data/agent/users.json")
ALLOWED = set(USERS[USER]["clusters"])
DB_PATH = os.getenv("AGRO_DB", str(DB))

MAX_FIELDS, MAX_LIST = 30, 50


if not os.path.exists(DB_PATH):
    sys.exit(f"the database {DB_PATH} is not there: run `make agent-db`")


def connect():
    """A read-only connection to the database of the server (mode=ro, PRAGMA query_only)."""
    return fd.connect(DB_PATH)


DBC = connect()
FIELDS = fd.fields_of(DBC)
REGIONS = tuple(sorted({f["region"] for f in FIELDS.values()}))
DISTRICTS = {f["district"] for f in FIELDS.values()}
UNITS_OF_DATA = {f["unit"] for f in FIELDS.values()}
CROPS = tuple(sorted({r[0] for r in DBC.execute("SELECT DISTINCT culture FROM daily")} - NOT_A_CROP))

Metric = Literal[tuple(METRICS)]
Region = Literal[REGIONS]
Crop = Literal[CROPS]
Source = Literal["JRC", "Ukrhydrometcenter"]


def described(tool: str, arg: str, *constraints, **field):
    """Field(description=...) from prompts/mcp/tools-<version>.json."""
    return Field(*constraints, description=DESCRIPTIONS[tool]["params"][arg], **field)


# ---------------------------------------------------------------- results (the outputSchema of every tool)

class FieldRow(BaseModel):
    field_id: str
    cluster: str
    unit: str
    region: str
    district: str
    crop: str | None = None


class FieldList(BaseModel):
    count: int
    shown: int
    unavailable_fields: int
    fields: list[FieldRow]


class FieldMetric(BaseModel):
    field_id: str
    metric: str
    date_from: str
    date_to: str
    value: float
    norm: float | None
    norm_years: int
    deviation_pct: float | None
    culture: str | None
    deviation_c: float | None = None        # the soil temperature: the difference from the norm, °C
    days: int
    unit: str
    source: str


class FieldValue(BaseModel):
    field_id: str
    value: float | None


class GroupMetric(BaseModel):
    metric: str
    date_from: str
    date_to: str
    group: dict[str, str]
    n_fields: int
    value: float
    norm: float | None
    norm_years: int
    deviation_pct: float | None
    unavailable_fields: int
    deviation_c: float | None = None        # the soil temperature: the difference from the norm, °C
    unit: str
    source: str
    fields_total: int | None = None
    fields: list[FieldValue] | None = None


class BulletinFacts(BaseModel):
    doc_id: str
    text_id: str
    source: str
    year: int
    month: int
    decade: int | None
    soil_moisture: dict
    hazards: list[str]
    crops: list[dict]
    yield_outlook: list[dict]


class FactsResult(BaseModel):
    note: str
    bulletins: list[BulletinFacts]


# ---------------------------------------------------------------- helpers (the computation: fielddata.py)

def _tool_error(e: fd.FieldError) -> ToolError:
    return ToolError(str(e))


def _period(date_from: date, date_to: date) -> tuple[int, str, str]:
    try:
        return fd.period(date_from, date_to)
    except fd.FieldError as e:
        raise _tool_error(e) from None


def _rows(metric: str, ids: list[str], year: int, md_from: str, md_to: str) -> list[tuple]:
    return fd.rows(DBC, metric, ids, year, md_from, md_to)


def _norm(metric: str, ids: list[str], year: int, md_from: str, md_to: str) -> tuple[float | None, int]:
    return fd.norm(DBC, metric, ids, year, md_from, md_to)


_kind, _round, _deviation, _mean, _genitive = fd.kind, fd.rounded, fd.deviation, fd.mean, fd.genitive


def _group(region: str | None, district: str | None, unit: str | None) -> tuple[list[str], int]:
    """Accessible field ids of the group and the number of fields of the group in other clusters."""
    if district is not None and district not in DISTRICTS:
        raise ToolError(f"422: району {district!r} немає серед полів компанії; список полів — list_fields")
    if unit is not None and unit not in UNITS_OF_DATA:
        raise ToolError(f"422: мехзагону {unit!r} немає; формат 'Мехзагін NN'")
    group = [f for f in FIELDS.values() if (region is None or f["region"] == region)
             and (district is None or f["district"] == district) and (unit is None or f["unit"] == unit)]
    mine = [f["field_id"] for f in group if f["cluster"] in ALLOWED]
    foreign = sorted({f["cluster"] for f in group if f["cluster"] not in ALLOWED})
    if group and not mine:
        what = unit or district or region
        raise ToolError(f"403: {what} — це поля {', '.join(_genitive(c) for c in foreign)}; користувач {USER} має доступ лише до "
                        f"{', '.join(sorted(ALLOWED))}. Доступ надає адміністратор.")
    return mine, len(group) - len(mine)


# ---------------------------------------------------------------- the server

server = MCPServer("agro-fields", log_level="WARNING")     # stderr: no INFO line for every expected 403 / 404
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)


@server.tool(description=DESCRIPTIONS["list_fields"]["description"], annotations=READ_ONLY)
def list_fields(region: Annotated[Region | None, described("list_fields", "region")] = None,
                district: Annotated[str | None, described("list_fields", "district", max_length=60)] = None,
                unit: Annotated[str | None, described("list_fields", "unit", pattern=r"^Мехзагін \d{2}$")] = None,
                crop: Annotated[Crop | None, described("list_fields", "crop")] = None,
                year: Annotated[int | None, described("list_fields", "year", ge=2018, le=2026)] = None) -> FieldList:
    if crop and not year:
        raise ToolError("422: crop needs year (the main crop of a field changes from year to year)")
    ids, hidden = _group(region, district, unit)
    rows = []
    for fid in ids:
        main = fd.main_crop(DBC, fid, year) if year else None
        if crop and main != crop:
            continue
        rows.append(FieldRow(**FIELDS[fid], crop=main))
    return FieldList(count=len(rows), shown=min(len(rows), MAX_LIST), unavailable_fields=hidden, fields=rows[:MAX_LIST])


@server.tool(description=DESCRIPTIONS["get_field_metric"]["description"], annotations=READ_ONLY)
def get_field_metric(field_id: Annotated[str, described("get_field_metric", "field_id", pattern=r"^F-\d{3}$")],
                     metric: Annotated[Metric, described("get_field_metric", "metric")],
                     date_from: Annotated[date, described("get_field_metric", "date_from", ge=date(2018, 1, 1))],
                     date_to: Annotated[date, described("get_field_metric", "date_to", le=date(2026, 12, 31))]
                     ) -> FieldMetric:
    try:
        return FieldMetric(**fd.field_metric(DBC, FIELDS, field_id, metric, date_from, date_to, ALLOWED, USER))
    except fd.FieldError as e:
        raise _tool_error(e) from None


@server.tool(description=DESCRIPTIONS["get_group_metric"]["description"], annotations=READ_ONLY)
def get_group_metric(metric: Annotated[Metric, described("get_group_metric", "metric")],
                     date_from: Annotated[date, described("get_group_metric", "date_from", ge=date(2018, 1, 1))],
                     date_to: Annotated[date, described("get_group_metric", "date_to", le=date(2026, 12, 31))],
                     region: Annotated[Region | None, described("get_group_metric", "region")] = None,
                     district: Annotated[str | None, described("get_group_metric", "district", max_length=60)] = None,
                     unit: Annotated[str | None, described("get_group_metric", "unit", pattern=r"^Мехзагін \d{2}$")] = None,
                     crop: Annotated[Crop | None, described("get_group_metric", "crop")] = None,
                     by_field: Annotated[bool, described("get_group_metric", "by_field")] = False) -> GroupMetric:
    year, a, b = _period(date_from, date_to)
    mine, hidden = _group(region, district, unit)
    rows = [r for r in _rows(metric, mine, year, a, b) if crop is None or r[2] == crop]
    ids = sorted({r[0] for r in rows if r[1] is not None})            # fields with a value, not just a row
    value = _mean(rows)
    if value is None:
        raise ToolError(f"404: немає {metric} доступних полів цієї групи за {date_from} … {date_to}")
    norm, years = _norm(metric, ids, year, a, b)
    kind = _kind(metric)
    out = GroupMetric(metric=metric, date_from=str(date_from), date_to=str(date_to),
                      group={k: v for k, v in (("region", region), ("district", district), ("unit", unit),
                                               ("crop", crop)) if v},
                      n_fields=len(ids), value=round(value, 3), norm=_round(norm), norm_years=years,
                      deviation_pct=_deviation(value, norm, metric), deviation_c=fd.deviation_c(value, norm, metric),
                      unavailable_fields=hidden, unit=UNITS[kind],
                      source=SOURCES[kind])
    if by_field:
        per = [FieldValue(field_id=i, value=_round(_mean([r for r in rows if r[0] == i]))) for i in ids]
        out.fields, out.fields_total = per[:MAX_FIELDS], len(per)
    return out


@server.tool(description=DESCRIPTIONS["get_bulletin_facts"]["description"], annotations=READ_ONLY)
def get_bulletin_facts(year: Annotated[int, described("get_bulletin_facts", "year", ge=2015, le=2030)],
                       month: Annotated[int, described("get_bulletin_facts", "month", ge=1, le=12)],
                       decade: Annotated[int | None, described("get_bulletin_facts", "decade", ge=1, le=3)] = None,
                       source: Annotated[Source | None, described("get_bulletin_facts", "source")] = None
                       ) -> FactsResult:
    rows = DBC.execute("SELECT text_id, doc_id, source, year, month, decade, soil_status, soil_layer, min_mm, max_mm, "
                       "deficit_oblasts, crops, hazards, yield_outlook FROM bulletin_facts WHERE year = ? AND month = ? "
                       "AND (? IS NULL OR decade = ?) AND (? IS NULL OR source = ?) ORDER BY text_id",
                       (year, month, decade, decade, source, source)).fetchall()
    if not rows:
        raise ToolError(f"404: немає витягнутих фактів бюлетенів за {year}-{month:02d}"
                        + (f", декада {decade}" if decade else "") + "; шукай у тексті: search_bulletins")
    out = [BulletinFacts(text_id=r[0], doc_id=r[1], source=r[2], year=r[3], month=r[4], decade=r[5],
                         soil_moisture={"status": r[6], "layer": r[7], "min_mm": r[8], "max_mm": r[9],
                                        "deficit_oblasts": json.loads(r[10])},
                         crops=json.loads(r[11]), hazards=json.loads(r[12]), yield_outlook=json.loads(r[13]))
           for r in rows]
    return FactsResult(note="Факти витягнуті автоматично в ДЗ 1 і можуть бути неповними; точне формулювання — "
                            "search_bulletins.", bulletins=out)


@server.resource("agro://metrics", mime_type="text/markdown")
def metrics() -> str:
    """The metrics of the field data, their units, the norm and the group: the host puts it into the system prompt."""
    return METRICS_TEXT


def _check_descriptions() -> None:
    """Every tool and every argument has a description in the file, and the file has nothing extra."""
    import asyncio

    tools = {t.name: t for t in asyncio.run(server.list_tools())}
    if set(tools) != set(DESCRIPTIONS):
        sys.exit(f"tools-{VERSION}.json: tools {sorted(set(DESCRIPTIONS) ^ set(tools))} do not match the server")
    for name, t in tools.items():
        args = set(t.input_schema.get("properties", {}))
        if args != set(DESCRIPTIONS[name]["params"]):
            sys.exit(f"tools-{VERSION}.json: arguments of {name} {sorted(args ^ set(DESCRIPTIONS[name]['params']))}")


def main() -> None:
    _check_descriptions()
    server.run()


if __name__ == "__main__":
    main()
