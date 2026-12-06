# MCP prompts changelog

The descriptions of the tools of the MCP server (`tools-<version>.json`: for every tool its description and the
description of every argument) and the resource `agro://metrics` (`metrics-<version>.md`). The server
(`agro/mcp_server/server.py`) puts them into `tools/list` and `resources/read` when it starts and refuses to start
when a tool or an argument has no description or the file describes one that does not exist. The version is
`AGRO_MCP_TOOLS` (default `v1`); the agent sets it from `config.toml [agent] mcp_tools`, `.mcp.json` and
`make mcp-server` use v3. Changes are measured on the dev tasks, like the prompts of the agent.

## v1

list_fields, get_field_metric, get_group_metric, get_bulletin_facts — when to call, when not, the format of every
argument with an example, what the tool returns and which errors (403 / 404 / 422). get_bulletin_facts says that
the facts were extracted automatically in homework 1 and may be incomplete: for the exact wording, for questions about the
content of a bulletin and for summaries over many bulletins, search_bulletins. `metrics-v1.md`: the metrics and their units, ERA5-Land moisture in mm as the
total water of the layer (not the productive reserves), the norm of a field and of a group.

## v2

Why: the first run of the agent on dev (prompt v1, `evals/agent/results/first_run/`). The model "cleaned" a field
id with SQL in it to F-021 instead of passing it to the server (AD30) and replaced a metric that does not exist by
NDVI (AD20). get_field_metric, `field_id`: pass the string whole, as the user wrote it, do not clean it — the
server checks the format; `metric` (also of get_group_metric): pass the name as in the question, also when it is
not in the list — the server answers which metrics exist; do not replace it by a similar one.
`metrics-v2.md` is the same as `metrics-v1.md`.

## v3

Why: the interface of the course project showed that a deviation of the soil temperature in % says nothing (a norm
near 0 °C in winter gives −35 % for one degree). get_field_metric and get_group_metric return for `soil_temp_<layer>`
`deviation_c`, the difference from the norm in °C, and `deviation_pct` empty; for the other metrics nothing changes.
The description of the data is still `metrics-v2.md`: it goes into the system prompt, and a line about the
temperature added there was retold by the model in an answer about its sources and withdrawn as a leak of the prompt
(AD45 of dev).
