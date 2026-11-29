"""The database of the MCP server: data/agent/*.parquet + the facts of homework 1 -> .cache/agent/agro_data.sqlite.

    python main.py agent db        # make agent-db

Tables (the server reads only these, with fixed queries):
    fields          field_id, cluster, unit, region, district            (138 fields, invented ids F-001 ... F-138)
    daily           field_id, date, culture, crop_type, the metrics of METRICS that come by day
    ndvi            field_id, date, ndvi                                 (Sentinel-3, dates of the images)
    bulletin_facts  the facts homework 1 extracted from the bulletins (results/extract/<run>.jsonl), one row per text
    meta            version, sha256 of every source file, number of rows of every table
The server opens the file read-only; the database is re-created from git by this command.
"""

import hashlib
import json
import re
import sqlite3

from ..agent.settings import AGENT_CACHE, AGENT_DATA
from ..common.settings import ROOT

DB = AGENT_CACHE / "agro_data.sqlite"
FACTS = ROOT / "results" / "extract" / "gpt4o_mini__v2__t0.jsonl"     # the run of homework 1 the agent uses
VERSION = "1"

# metric of the tools -> column of the database (and of fields_daily.parquet)
METRICS = {
    "moisture_0-20": ("moisture_0_20", "ecmwf_moisture_0-20cm"),
    "moisture_20-40": ("moisture_20_40", "ecmwf_moisture_20-40cm"),
    "moisture_40-60": ("moisture_40_60", "ecmwf_moisture_40-60cm"),
    "moisture_60-80": ("moisture_60_80", "ecmwf_moisture_60-80cm"),
    "moisture_80-100": ("moisture_80_100", "ecmwf_moisture_80-100cm"),
    "moisture_0-100": ("moisture_0_100", "ecmwf_moisture_0-100cm"),
    "soil_temp_0-20": ("soil_temp_0_20", "ecmwf_temp_0-20cm"),
    "soil_temp_20-40": ("soil_temp_20_40", "ecmwf_temp_20-40cm"),
    "soil_temp_40-60": ("soil_temp_40_60", "ecmwf_temp_40-60cm"),
    "soil_temp_60-80": ("soil_temp_60_80", "ecmwf_temp_60-80cm"),
    "soil_temp_80-100": ("soil_temp_80_100", "ecmwf_temp_80-100cm"),
    "soil_temp_0-100": ("soil_temp_0_100", "ecmwf_temp_0-100cm"),
    "lai": ("lai", "lai"),
    "fpar": ("fpar", "fpar"),
    "ndvi": ("ndvi", "ndvi"),
}
_PERIOD = re.compile(r"_(\d{4})-(\d{2})(?:-d(\d))?")


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _source(text_id: str) -> str:
    return "JRC" if text_id.startswith("en_jrc") else "Ukrhydrometcenter"


def fact_rows(path=FACTS) -> list[tuple]:
    """One row per text that homework 1 extracted (failed texts are left out). The period comes from the
    id of the text (the model does not always write the year), doc_id is the id of the corpus document."""
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        r = json.loads(line)
        p = r.get("parsed")
        if not p:
            continue
        y, m, d = _PERIOD.search(r["text_id"]).groups()
        sm = p["soil_moisture"]
        out.append((r["text_id"], r["text_id"].split("__")[0], _source(r["text_id"]), int(y), int(m),
                    int(d) if d else None, sm["status"], sm["layer"], sm["min_mm"], sm["max_mm"],
                    json.dumps(sm["deficit_oblasts"]), json.dumps(p["crops"], ensure_ascii=False),
                    json.dumps(p["hazards"]), json.dumps(p["yield_outlook"]), r["model"], r["prompt_version"]))
    return out


def build(path=DB) -> dict:
    import pandas as pd

    files = {n: AGENT_DATA / f"{n}.parquet" for n in ("fields", "fields_daily", "fields_ndvi")}
    fields = pd.read_parquet(files["fields"]).rename(columns={"Region": "region", "District": "district"})
    daily = pd.read_parquet(files["fields_daily"])
    ndvi = pd.read_parquet(files["fields_ndvi"])
    by_day = {col: src for col, src in METRICS.values() if col != "ndvi"}
    daily = daily.rename(columns={"Date": "date", "Culture": "culture", "crop_type_model": "crop_type",
                                  **{src: col for col, src in by_day.items()}})
    daily = daily[["field_id", "date", "culture", "crop_type", *by_day]]
    ndvi = ndvi.rename(columns={"Date": "date"})
    for df in (daily, ndvi):
        df["date"] = df["date"].astype(str).str[:10]

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with sqlite3.connect(tmp) as db:
        fields.to_sql("fields", db, index=False)
        daily.to_sql("daily", db, index=False)
        ndvi.to_sql("ndvi", db, index=False)
        db.execute("""CREATE TABLE bulletin_facts (text_id TEXT PRIMARY KEY, doc_id TEXT, source TEXT, year INT,
            month INT, decade INT, soil_status TEXT, soil_layer TEXT, min_mm INT, max_mm INT, deficit_oblasts TEXT,
            crops TEXT, hazards TEXT, yield_outlook TEXT, model TEXT, prompt_version TEXT)""")
        db.executemany(f"INSERT INTO bulletin_facts VALUES ({','.join('?' * 16)})", fact_rows())
        db.execute("CREATE UNIQUE INDEX daily_key ON daily (field_id, date)")
        db.execute("CREATE INDEX ndvi_key ON ndvi (field_id, date)")
        db.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        counts = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                  for t in ("fields", "daily", "ndvi", "bulletin_facts")}
        meta = {"version": VERSION, **{f"sha256 {p.name}": _sha(p) for p in [*files.values(), FACTS]},
                **{f"rows {t}": str(n) for t, n in counts.items()}}
        db.executemany("INSERT INTO meta VALUES (?, ?)", meta.items())
    tmp.replace(path)
    return counts


def main() -> None:
    counts = build()
    print(f"{DB.relative_to(ROOT)}: " + ", ".join(f"{t} {n}" for t, n in counts.items()))
