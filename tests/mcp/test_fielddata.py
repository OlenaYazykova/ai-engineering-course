"""The computation of the field data shared by the MCP server and the API (agro/mcp_server/fielddata.py)."""

import asyncio
from datetime import date

import pytest
from mcp import Client

from agro.mcp_server import fielddata as fd
from agro.mcp_server import server as srv

F021 = ("F-021", "lai", date(2023, 7, 1), date(2023, 7, 10))


def tool(args: dict):
    async def go():
        async with Client(srv.server) as c:
            return (await c.call_tool("get_field_metric", args)).structured_content
    return asyncio.run(go())


def test_the_tool_of_the_agent_is_the_shared_function():
    fid, metric, a, b = F021
    out = fd.field_metric(srv.DBC, srv.FIELDS, fid, metric, a, b, srv.ALLOWED, srv.USER)
    assert tool({"field_id": fid, "metric": metric, "date_from": str(a), "date_to": str(b)}) == out
    assert out["norm_years"] == 7 and (out["value"], out["norm"], out["deviation_pct"], out["culture"]) == (3.841, 3.97, -3.3, "Кукурудза")


def test_the_soil_temperature_deviates_in_degrees_not_in_percent():
    """A % of a norm near 0 °C means nothing: deviation_c (°C), deviation_pct empty; the other metrics as before."""
    out = fd.field_metric(srv.DBC, srv.FIELDS, "F-021", "soil_temp_0-20", date(2023, 1, 1), date(2023, 1, 10),
                          srv.ALLOWED, srv.USER)
    assert out["deviation_pct"] is None and out["deviation_c"] == round(out["value"] - out["norm"], 1)
    assert tool({"field_id": "F-021", "metric": "soil_temp_0-20", "date_from": "2023-01-01",
                 "date_to": "2023-01-10"})["deviation_c"] == out["deviation_c"]
    lai = fd.field_metric(srv.DBC, srv.FIELDS, *F021, srv.ALLOWED, srv.USER)
    assert lai["deviation_c"] is None and lai["deviation_pct"] == -3.3
    assert fd.deviation(1.0, 0.5, "soil_temp_0-20") is None and fd.deviation(1.0, 0.5, "lai") == 100.0


def test_the_norm_is_the_mean_of_the_other_years_that_have_data():
    years = fd.norm_by_year(srv.DBC, "lai", ["F-021"], 2023, "07-01", "07-10")
    assert 2023 not in [y for y, _ in years] and {y for y, _ in years} <= set(fd.NORM_YEARS)
    value, n = fd.norm(srv.DBC, "lai", ["F-021"], 2023, "07-01", "07-10")
    assert n == len(years) and value == pytest.approx(sum(m for _, m in years) / n)


@pytest.mark.parametrize("args, status", [
    (("F-999", "lai", date(2023, 7, 1), date(2023, 7, 10)), 404),
    (("F-021", "lai", date(2023, 7, 10), date(2023, 7, 1)), 422),
    (("F-021", "lai", date(2023, 12, 1), date(2024, 1, 10)), 422),
    (("F-021", "ndvi", date(2026, 7, 1), date(2026, 7, 10)), 404),
])
def test_errors_have_the_status_of_the_case(args, status):
    with pytest.raises(fd.FieldError) as e:
        fd.field_metric(srv.DBC, srv.FIELDS, *args, srv.ALLOWED, srv.USER)
    assert e.value.status == status and str(e.value).startswith(f"{status}: ")


def test_another_cluster_is_403_with_the_name_of_the_cluster():
    with pytest.raises(fd.FieldError) as e:
        fd.check_field(srv.FIELDS, "F-021", {"Кластер 5"}, "agronomist_k5")
    assert e.value.status == 403 and srv.FIELDS["F-021"]["cluster"].replace("Кластер ", "Кластера ") in e.value.text


def test_tools_v3_keep_the_description_of_the_data_of_v2():
    """The description of the data goes into the system prompt: tools v3 changed a result, not that text."""
    assert srv.METRICS_OF.get("v3") == "v2" and not (srv.PROMPTS / "metrics-v3.md").exists()
