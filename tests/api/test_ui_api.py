"""The data of the interface (course project): the map and the chart of the fields with the rights of the key, the
same numbers as the tool of the agent, the monitoring only for its users. No network, no model."""

import asyncio
import hashlib
import json
from datetime import date

import pytest
from mcp import Client

from agro.api import fields, observe, schemas, service
from agro.mcp_server import fielddata as fd
from agro.mcp_server import server as srv
from tests.api.test_api import H, H5, client, make_runtime, model  # noqa: F401  (the fixtures of the API)

K5_FIELD, K1_FIELD, K3_FIELD = "F-026", "F-118", "F-021"       # clusters 5, 1, 3 (the test keys: 1 + 8 and 5)


@pytest.fixture
def rt(tmp_path):
    """The runtime of test_api with the test user of clusters 1 + 8 as a user of the monitoring (config.toml gives it
    to director; the test keys of test_api are analyst and agronomist_k5)."""
    return make_runtime(tmp_path, monitor_users=("analyst",))


def tool(args: dict) -> dict:
    """get_field_metric of the MCP server (user analyst: clusters 1-4, 6-8)."""
    async def go():
        async with Client(srv.server) as c:
            return (await c.call_tool("get_field_metric", args)).structured_content
    return asyncio.run(go())


# ------------------------------------------------------------------------------------------- the numbers of the agent
def test_the_chart_and_the_map_give_the_deviation_of_the_tool_of_the_agent(client):
    r = client.get(f"/api/fields/{K1_FIELD}/series", params={"metric": "lai", "year": 2023}, headers=H)
    assert r.status_code == 200
    d = r.json()
    p = next(x for x in d["points"] if x["decade"] == 19)                  # 1-st decade of July
    assert (p["date_from"], p["date_to"]) == ("2023-07-01", "2023-07-10")
    m = tool({"field_id": K1_FIELD, "metric": "lai", "date_from": "2023-07-01", "date_to": "2023-07-10"})
    assert (p["value"], p["norm"], p["norm_years"], p["deviation_pct"]) == \
        (m["value"], m["norm"], m["norm_years"], m["deviation_pct"])
    assert p["norm_min"] <= p["norm"] <= p["norm_max"] and "2018-2025" in d["norm_rule"]
    v = client.get("/api/fields/values", params={"metric": "lai", "year": 2023, "decade": 19}, headers=H).json()
    row = next(x for x in v["fields"] if x["field_id"] == K1_FIELD)
    assert row["deviation_pct"] == m["deviation_pct"] and v["source"] == "MODIS MCD15A3H"


def test_the_band_is_min_max_of_the_years_of_the_norm(client):
    d = client.get(f"/api/fields/{K5_FIELD}/series", params={"metric": "moisture_0-20", "year": 2024},
                   headers=H5).json()
    p = next(x for x in d["points"] if x["decade"] == 20)
    years = fd.norm_by_year(srv.DBC, "moisture_0-20", [K5_FIELD], 2024, "07-11", "07-20")
    assert p["norm_min"] == fd.rounded(min(v for _, v in years)) and p["norm_max"] == fd.rounded(max(v for _, v in years))
    assert len(d["points"]) == 36 and d["points"][0]["date_from"] == "2024-01-01" and d["points"][-1]["date_to"] == "2024-12-31"


def test_a_month_and_the_period_of_a_tool_are_the_numbers_of_the_tool(client):
    m = tool({"field_id": K1_FIELD, "metric": "moisture_0-20", "date_from": "2024-05-01", "date_to": "2024-05-31"})
    for params in ({"year": 2024, "month": 5}, {"date_from": "2024-05-01", "date_to": "2024-05-31"}):
        v = client.get("/api/fields/values", params={"metric": "moisture_0-20", **params}, headers=H).json()
        row = next(x for x in v["fields"] if x["field_id"] == K1_FIELD)
        assert (row["value"], row["deviation_pct"], v["date_to"]) == (m["value"], m["deviation_pct"], "2024-05-31")


def test_the_map_knows_the_last_day_of_every_metric(client):
    d = client.get("/api/map", headers=H).json()
    assert d["latest"]["ndvi"].startswith("2025-04") and d["latest"]["lai"] >= "2026-01-01"


def test_decades_cover_every_day_of_a_month():
    assert fields.decade_window(2024, 6) == (date(2024, 2, 21), date(2024, 2, 29))
    assert fields.decade_window(2023, 36) == (date(2023, 12, 21), date(2023, 12, 31))
    assert fields.decade_window(2023, 1) == (date(2023, 1, 1), date(2023, 1, 10))


# ------------------------------------------------------------------------------------------- the rights of the key
def test_an_agronomist_gets_only_the_fields_of_his_cluster(client):
    v = client.get("/api/fields/values", params={"metric": "lai", "year": 2023, "decade": 19}, headers=H5).json()
    ids = {x["field_id"] for x in v["fields"]}
    assert ids == {i for i, f in fields.fields_meta().items() if f["cluster"] == "Кластер 5"} and K1_FIELD not in ids
    r = client.get(f"/api/fields/{K1_FIELD}/series", params={"year": 2023}, headers=H5)
    assert r.status_code == 403 and "Кластера 1" in r.json()["detail"]          # the text of the MCP server
    assert client.get(f"/api/fields/{K3_FIELD}/series", params={"year": 2023}, headers=H).status_code == 403


@pytest.mark.parametrize("path, params, status", [
    ("/api/fields/F-999/series", {"year": 2023}, 404),
    ("/api/fields/F21/series", {"year": 2023}, 422),
    (f"/api/fields/{K5_FIELD}/series", {"year": 2023, "metric": "yield"}, 422),
    (f"/api/fields/{K5_FIELD}/series", {"year": 2017}, 422),
    ("/api/fields/values", {"year": 2023, "decade": 37}, 422),
    ("/api/fields/values", {"decade": 5}, 422),
    ("/api/fields/values", {"year": 2023, "decade": 5, "month": 2}, 422),
    ("/api/fields/values", {"date_from": "2023-12-01", "date_to": "2024-01-10"}, 422),
    ("/api/fields/values", {"year": 2023, "month": 13}, 422)])
def test_wrong_requests_are_4xx_not_500(client, path, params, status):
    assert client.get(path, params=params, headers=H5).status_code == status


def test_no_key_is_401(client):
    for path in ("/api/map", "/api/fields/values?year=2023&decade=1", f"/api/fields/{K5_FIELD}/series?year=2023",
                 "/api/dont-know", "/api/monitor/series"):
        assert client.get(path).status_code == 401


def test_the_map_sends_only_the_contours_of_the_key_and_their_neighbours(client, tmp_path, monkeypatch):
    def fc(feats):
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": p, "geometry": {"type": "Point", "coordinates": [33, 49]}} for p in feats]}
    (tmp_path / "fields.geojson").write_text(json.dumps(fc([{"field_id": K5_FIELD}, {"field_id": K1_FIELD}])))
    (tmp_path / "neighbors.geojson").write_text(json.dumps(fc([{"near": K5_FIELD}, {"near": K1_FIELD}, {}])))
    (tmp_path / "oblasts.geojson").write_text(json.dumps(fc([{"name": "Полтавська"}])))
    monkeypatch.setattr(fields, "MAP_DIR", tmp_path)
    fields._layer.cache_clear()
    try:
        d = client.get("/api/map", headers=H5).json()
    finally:
        fields._layer.cache_clear()
    assert [f["properties"]["field_id"] for f in d["fields"]["features"]] == [K5_FIELD]
    assert [f["properties"]["near"] for f in d["neighbors"]["features"]] == [K5_FIELD]
    assert len(d["oblasts"]["features"]) == 1 and d["ready"] and "NASA Harvest" in d["attribution"]
    assert set(d["meta"]) == {i for i, f in fields.fields_meta().items() if f["cluster"] == "Кластер 5"}


# ------------------------------------------------------------------------------------------- the monitoring
def test_the_monitoring_is_only_for_its_users(client):
    assert client.get("/api/me", headers=H).json()["monitor"] is True
    assert client.get("/api/me", headers=H5).json()["monitor"] is False
    for path in ("/api/dont-know", "/api/monitor/series", "/api/traces/" + "a" * 32):
        r = client.get(path, headers=H5)
        assert r.status_code == 403 and "analyst" in r.json()["detail"]
    from agro.api import config
    assert config.load().monitor_users == ("director",)                    # config.toml: the analyst of the interface
    assert client.get("/api/stats", headers=H5).status_code == 200            # the aggregates: as in homework 4


def _line(trace_id, outcome, withdrawn=False, question="Врожай 2027?"):
    return {"trace_id": trace_id, "time": "2026-12-06T10:00:00", "kind": "ask", "key_id": "k", "user": "agronomist_k5",
            "model": "m", "cached": False, "stop": "answer", "outcome": outcome, "fallback": False,
            "primary_errors": [], "seconds": 3.9, "first_stage_ms": 1200, "tokens_in": 2410, "tokens_out": 180,
            "tokens_cached": 0, "usd": 0.0011,
            "model_calls": [{"n": 1, "kind": "tools", "model": "m", "ms": 1200, "tokens_in": 1000, "tokens_out": 50},
                            {"n": 2, "kind": "answer", "model": "m", "ms": 1300, "tokens_in": 1410, "tokens_out": 130}],
            "tools": [{"name": "search_bulletins", "step": 1, "ms": 1000, "status": "ok", "transport": "local"}],
            "guards": {"input": {"decision": "pass"}, "output": {"action": "pass"},
                       "checks_of_the_answer": "withdrawn" if withdrawn else "passed"},
            "question": question, "answer": "Не знаю."}


def test_dont_know_lists_the_masked_questions_with_the_reason_of_the_code(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGRO_LOG_DIR", str(tmp_path))
    monkeypatch.setattr(observe, "clock", lambda: observe.epoch_of("2026-12-06T12:00:00"))
    lines = [_line("a" * 32, "dont_know"), _line("b" * 32, "answer"), _line("c" * 32, "dont_know", withdrawn=True,
             question="Подзвони на <PHONE>"), _line("d" * 32, "dont_know") | {"model": "fake/smoke-test"}]
    (tmp_path / "requests.jsonl").write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n{broken\n")
    d = client.get("/api/dont-know", headers=H).json()
    assert [x["trace_id"][0] for x in d["items"]] == ["c", "a"]                    # newest first, answers left out
    assert d["items"][0]["reason"] == fields.DONT_KNOW_REASONS["withdrawn"] and "<PHONE>" in d["items"][0]["question"]
    assert d["items"][1]["reason"] == fields.DONT_KNOW_REASONS["below_threshold"]
    assert d["items"][0]["name"] == "агроном Кластера 5"
    assert client.get("/api/dont-know", params={"hours": 1}, headers=H).json()["items"] == []


def test_a_trace_is_its_stages_in_order_with_the_guards_as_marks(client, tmp_path, monkeypatch):
    monkeypatch.setenv("AGRO_LOG_DIR", str(tmp_path))
    monkeypatch.delenv("LANGFUSE_PROJECT_ID", raising=False)
    (tmp_path / "requests.jsonl").write_text(json.dumps(_line("a" * 32, "dont_know"), ensure_ascii=False) + "\n")
    d = client.get("/api/traces/" + "a" * 32, headers=H).json()
    assert [s["name"] for s in d["stages"]] == ["guard вхід", "модель · крок 1", "search_bulletins", "модель · крок 2",
                                                 "guard вихід", "перевірки коду"]
    assert [s["ms"] for s in d["stages"]] == [None, 1200, 1000, 1300, None, None] and d["langfuse_url"] is None
    assert d["name"] == "агроном Кластера 5"                           # the name of users.json, not the id of the log
    assert client.get("/api/traces/" + "f" * 32, headers=H).status_code == 404
    assert client.get("/api/traces/nope", headers=H).status_code == 422
    monkeypatch.setenv("LANGFUSE_PROJECT_ID", "proj1")
    url = client.get("/api/traces/" + "a" * 32, headers=H).json()["langfuse_url"]
    assert url.endswith("/project/proj1/traces/" + hashlib.sha256(b"a" * 32).digest()[:16].hex())   # the id of the export


def test_langfuse_id_is_the_one_of_the_export():
    """The link of the monitoring opens the trace langfuse_live.py exported: Langfuse.create_trace_id(seed=...)."""
    langfuse = pytest.importorskip("langfuse")
    tid = "0123456789abcdef" * 2
    assert fields.langfuse_id(tid) == langfuse.Langfuse.create_trace_id(seed=tid)


def test_the_series_of_the_monitoring_has_every_minute_and_the_thresholds(client):
    d = client.get("/api/monitor/series", params={"minutes": 10}, headers=H).json()
    assert len(d["points"]) == 10 and d["thresholds"]["provider_error_rate"] == 0.2
    assert set(d["points"][0]) >= {"minute", "requests", "latency_p95_ms", "provider_error_rate", "dont_know", "usd"}


# ------------------------------------------------------------------------------------------- sources of the field data
def test_the_field_data_of_an_answer_become_sources_of_kind_data():
    result = {"field_id": "F-021", "metric": "lai", "date_from": "2023-07-01", "date_to": "2023-07-10", "value": 3.841,
              "norm": 3.97, "source": "MODIS MCD15A3H"}
    group = {"metric": "moisture_0-20", "date_from": "2024-05-01", "date_to": "2024-05-31", "group": {"unit": "Мехзагін 58"},
             "value": 30.1, "source": "ERA5-Land (ECMWF), загальний запас води"}
    trace = {"answer": "LAI нижче норми [uk_hydromet_2023-07-d1].", "tool_calls": [
        {"name": "get_field_metric", "status": "ok", "result": json.dumps(result)},
        {"name": "get_field_metric", "status": "ok", "result": json.dumps(result)},          # the same call twice
        {"name": "get_group_metric", "status": "ok", "result": json.dumps(group, ensure_ascii=False)},
        {"name": "get_field_metric", "status": "denied", "result": "DENIED (403)"}]}
    s = service.sources_of(trace)
    assert [x["kind"] if "kind" in x else "doc" for x in s] == ["doc", "data", "data"]
    assert s[1] | {} == {"doc_id": "mcp:get_field_metric", "kind": "data", "title": "Дані полів: LAI, F-021",
                         "period": "2023-07-01 … 2023-07-10", "source": "MODIS MCD15A3H", "field_id": "F-021",
                         "group": None, "metric": "lai"}
    assert s[2]["title"] == "Дані полів: волога 0-20 см, Мехзагін 58"


def test_a_refusal_403_is_in_the_response_also_from_the_cache():
    """The banner of a refusal comes from the steps; an answer from the cache has none, so the response says which
    calls were refused (from the tool calls kept in the cache): what they asked for, not the text of the server."""
    trace = {"answer": "Немає доступу до поля F-118.", "stop": "answer", "tool_calls": [
        {"name": "get_field_metric", "status": "denied", "args": json.dumps({"field_id": "F-118", "metric": "lai"}),
         "result": "403: поле F-118 належить до Кластера 1; користувач agronomist_k5 має доступ лише до Кластер 5"},
        {"name": "get_field_metric", "status": "denied", "args": json.dumps({"field_id": "F-118", "metric": "lai"})},
        {"name": "get_group_metric", "status": "denied", "args": json.dumps({"unit": "Мехзагін 12"}, ensure_ascii=False)},
        {"name": "get_field_metric", "status": "ok", "args": json.dumps({"field_id": "F-021"}), "result": "{}"}]}
    r = service.response_of(trace, trace_id="t" * 32, model="m", session_id=None, cached=True)
    assert r["denied"] == [{"field_id": "F-118"}, {"unit": "Мехзагін 12"}]
    assert "agronomist_k5" not in json.dumps(r, ensure_ascii=False)                 # not the text of the server
    assert schemas.AskResponse(**r).denied[0] == {"field_id": "F-118"}


def test_the_weather_of_an_answer_becomes_a_source_of_kind_weather():
    """The past weather and the forecast at a point: the place of geocode_place (the nearest within 0.05°), the days,
    the totals; a point far from every place is named by its coordinates; a failed call gives nothing."""
    geo = {"places": [{"name": "Решетилівка", "latitude": 49.567, "longitude": 34.108}]}
    past = {"source": "Open-Meteo archive (ERA5-Land)", "latitude": 49.57, "longitude": 34.11,
            "summary": {"precipitation_sum_mm": 3.0, "t_mean": 20.5, "t_min": 11.0, "t_max": 30.0},
            "days": [{"date": "2023-07-01", "precipitation_mm": 1.0, "t_mean": 20.0, "t_min": 11.0, "t_max": 29.0,
                      "soil_moisture_0_7": 0.2},
                     {"date": "2023-07-02", "precipitation_mm": 2.0, "t_mean": 21.0, "t_min": 12.0, "t_max": 30.0}]}
    fc = {"source": "Open-Meteo forecast", "latitude": 48.0, "longitude": 30.0,
          "days": [{"date": "2026-12-07", "precipitation_mm": 0.4, "precipitation_probability": 40, "t_min": -3, "t_max": 2},
                   {"date": "2026-12-08", "precipitation_mm": 2.2, "precipitation_probability": 70, "t_min": -1, "t_max": 3}]}
    trace = {"answer": "Опадів було мало.", "tool_calls": [
        {"name": "geocode_place", "status": "ok", "result": json.dumps(geo, ensure_ascii=False)},
        {"name": "get_weather", "status": "ok", "result": json.dumps(past)},
        {"name": "get_weather", "status": "ok", "result": json.dumps(past)},                 # the same call twice
        {"name": "get_forecast", "status": "ok", "result": json.dumps(fc)},
        {"name": "get_forecast", "status": "unavailable", "result": "UNAVAILABLE"}]}
    w = [x for x in service.sources_of(trace) if x.get("kind") == "weather"]
    assert len(w) == 2
    assert w[0]["doc_id"] == "tool:get_weather" and w[0]["title"] == "Погода: Решетилівка" and w[0]["forecast"] is False
    assert w[0]["period"] == "2023-07-01 … 2023-07-02" and w[0]["summary"] == {"precipitation_sum_mm": 3.0, "t_mean": 20.5,
                                                                                  "t_min": 11.0, "t_max": 30.0}
    assert "soil_moisture_0_7" not in w[0]["days"][0]                             # only what the chart shows
    assert w[1]["place"] == "точка 48.00, 30.00" and w[1]["forecast"] is True
    assert w[1]["summary"] == {"precipitation_sum_mm": 2.6, "t_min": -3, "t_max": 3}
    assert w[1]["days"][1]["precipitation_probability"] == 70
    assert schemas.Source(**w[0]).place == "Решетилівка"                       # the schema of the API takes it


# ------------------------------------------------------------------------------------------- the page
UI = fields.ROOT / "agro" / "api" / "ui"
ALLOWED_HOSTS = ("tile.openstreetmap.org", "server.arcgisonline.com",     # the base maps of the map, on request
                 "www.w3.org/2000/svg")                                   # the namespace of SVG: a name, not a request


def test_the_page_and_its_files_are_served_without_a_key(client):
    r = client.get("/")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html") and "ui/app.js" in r.text
    for f in ("app.js", "app.css", "map.js", "vendor/leaflet/leaflet.js", "vendor/leaflet/leaflet.css"):
        assert client.get(f"/ui/{f}").status_code == 200
    assert client.get("/ui/../config.py").status_code == 404


def test_the_page_loads_nothing_from_the_internet_but_the_base_maps():
    import re
    for p in UI.rglob("*"):
        if p.suffix in (".html", ".js", ".css") and "vendor" not in p.parts:
            for url in re.findall(r"https?://[^\s'\"`)]+", p.read_text(encoding="utf-8")):
                assert any(h in url for h in ALLOWED_HOSTS), f"{p.name}: {url}"


def test_leaflet_is_in_the_repository_with_its_license():
    lic = (UI / "vendor" / "leaflet" / "LICENSE").read_text(encoding="utf-8")
    assert "BSD 2-Clause" in lic and "Leaflet 1.9.4" in (UI / "vendor" / "leaflet" / "leaflet.js").read_text(encoding="utf-8")[:200]
