"""The field data of the company: one place for the value of a metric, its norm, the deviation and the rights.

The MCP server (server.py, the tools of the agent) and the API of the interface (agro/api/fields.py, the map and the
chart of a field) both call these functions with their own read-only connection and the clusters of their user, so
the deviation on the map and on the chart is the one the agent gives in its answer.

The norm of a window (a period within one year) is the mean of the same window in the other years of NORM_YEARS
that have data; norm_by_year() gives these yearly means, the band of the chart.
Errors are FieldError with the HTTP status of the case (403 another cluster, 404 no such field or no data, 422 a bad
period); the text is the one the agent reads, `str(e)` = "403: ...".
"""

import sqlite3
from collections import Counter
from datetime import date

from .db import METRICS

NORM_YEARS = range(2018, 2026)
MAX_DAYS = 184
NOT_A_CROP = {"unknown", "Після збирання", "Пар"}
SOURCES = {"moisture": "ERA5-Land (ECMWF), загальний запас води", "soil_temp": "ERA5-Land (ECMWF)",
           "lai": "MODIS MCD15A3H", "fpar": "MODIS MCD15A3H", "ndvi": "Sentinel-3"}
UNITS = {"moisture": "мм", "soil_temp": "°C", "lai": "м²/м²", "fpar": "частка 0–1", "ndvi": "індекс"}


class FieldError(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(f"{status}: {text}")
        self.status, self.text = status, text


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False)
    db.execute("PRAGMA query_only = ON")
    return db


def fields_of(db: sqlite3.Connection) -> dict[str, dict]:
    return {r[0]: dict(zip(("field_id", "cluster", "unit", "region", "district"), r))
            for r in db.execute("SELECT field_id, cluster, unit, region, district FROM fields ORDER BY field_id")}


def period(date_from: date, date_to: date) -> tuple[int, str, str]:
    if date_to < date_from:
        raise FieldError(422, "date_to is earlier than date_from")
    if date_from.year != date_to.year:
        raise FieldError(422, "the period must be within one year (the norm is the same window of other years)")
    if (date_to - date_from).days + 1 > MAX_DAYS:
        raise FieldError(422, f"the period is longer than {MAX_DAYS} days: ask for a shorter one")
    return date_from.year, date_from.isoformat()[5:], date_to.isoformat()[5:]


def kind(metric: str) -> str:
    return metric.split("_")[0] if metric.startswith("moisture") else "soil_temp" if metric.startswith("soil") else metric


def rounded(v: float | None, n: int = 3) -> float | None:
    return None if v is None else round(v, n)


def deviation(value: float, norm: float | None, metric: str = "") -> float | None:
    """The deviation from the norm in %; none for the soil temperature: a % of a norm near 0 °C means nothing."""
    return None if not norm or kind(metric) == "soil_temp" else round(100 * (value - norm) / norm, 1)


def deviation_c(value: float, norm: float | None, metric: str) -> float | None:
    """The soil temperature: the difference from the norm in °C (warmer +, colder −); none for the other metrics."""
    return round(value - norm, 1) if norm is not None and kind(metric) == "soil_temp" else None


def mean(rows: list[tuple], col: int = 1) -> float | None:
    vals = [r[col] for r in rows if r[col] is not None]
    return sum(vals) / len(vals) if vals else None


def rows(db: sqlite3.Connection, metric: str, ids: list[str], year: int, md_from: str, md_to: str) -> list[tuple]:
    """(field_id, value, culture) of the days of the window of one year, fixed query with parameters."""
    if not ids:
        return []
    marks = ",".join("?" * len(ids))
    a, b = f"{year}-{md_from}", f"{year}-{md_to}"
    if metric == "ndvi":
        sql = (f"SELECT n.field_id, n.ndvi, d.culture FROM ndvi n LEFT JOIN daily d ON d.field_id = n.field_id "
               f"AND d.date = n.date WHERE n.field_id IN ({marks}) AND n.date BETWEEN ? AND ?")
    else:
        sql = f"SELECT field_id, {METRICS[metric][0]}, culture FROM daily WHERE field_id IN ({marks}) AND date BETWEEN ? AND ?"
    return db.execute(sql, (*ids, a, b)).fetchall()


def norm_by_year(db: sqlite3.Connection, metric: str, ids: list[str], year: int, md_from: str,
                 md_to: str) -> list[tuple[int, float]]:
    """The mean of the window in every other year of NORM_YEARS that has data: the years of the norm."""
    return [(y, m) for y in NORM_YEARS if y != year for m in [mean(rows(db, metric, ids, y, md_from, md_to))]
            if m is not None]


def norm(db: sqlite3.Connection, metric: str, ids: list[str], year: int, md_from: str,
         md_to: str) -> tuple[float | None, int]:
    other = [m for _, m in norm_by_year(db, metric, ids, year, md_from, md_to)]
    return (sum(other) / len(other) if other else None), len(other)


def main_crop(db: sqlite3.Connection, field_id: str, year: int) -> str | None:
    found = db.execute("SELECT culture FROM daily WHERE field_id = ? AND date BETWEEN ? AND ?",
                       (field_id, f"{year}-04-01", f"{year}-09-30")).fetchall()
    counts = Counter(r[0] for r in found if r[0] not in NOT_A_CROP)
    return counts.most_common(1)[0][0] if counts else None


def span(db: sqlite3.Connection, metric: str, field_id: str) -> str:
    table, col = ("ndvi", "ndvi") if metric == "ndvi" else ("daily", METRICS[metric][0])
    lo, hi = db.execute(f"SELECT MIN(date), MAX(date) FROM {table} WHERE field_id = ? AND {col} IS NOT NULL",
                        (field_id,)).fetchone()
    return f"{lo} … {hi}" if lo else "немає жодного значення"


def genitive(cluster: str) -> str:
    return cluster.replace("Кластер ", "Кластера ")


def check_field(fields: dict[str, dict], field_id: str, allowed: set[str], user: str) -> dict:
    f = fields.get(field_id)
    if f is None:
        raise FieldError(404, f"поля {field_id} немає серед полів компанії (F-001 … F-{len(fields):03d})")
    if f["cluster"] not in allowed:
        raise FieldError(403, f"поле {field_id} належить до {genitive(f['cluster'])}; користувач {user} має доступ лише до "
                              f"{', '.join(sorted(allowed))}. Доступ надає адміністратор.")
    return f


def field_metric(db: sqlite3.Connection, fields: dict[str, dict], field_id: str, metric: str, date_from: date,
                 date_to: date, allowed: set[str], user: str) -> dict:
    """The value of a metric of one field over a period, its norm and the deviation: get_field_metric."""
    check_field(fields, field_id, allowed, user)
    year, a, b = period(date_from, date_to)
    found = rows(db, metric, [field_id], year, a, b)
    value = mean(found)
    if value is None:
        raise FieldError(404, f"немає {metric} поля {field_id} за {date_from} … {date_to}; дані поля: "
                              f"{span(db, metric, field_id)}")
    nv, years = norm(db, metric, [field_id], year, a, b)
    crops = Counter(r[2] for r in found if r[2] and r[2] not in NOT_A_CROP)
    k = kind(metric)
    return dict(field_id=field_id, metric=metric, date_from=str(date_from), date_to=str(date_to),
                value=round(value, 3), norm=rounded(nv), norm_years=years, deviation_pct=deviation(value, nv, metric),
                deviation_c=deviation_c(value, nv, metric),
                culture=crops.most_common(1)[0][0] if crops else None, days=len(found), unit=UNITS[k],
                source=SOURCES[k])
