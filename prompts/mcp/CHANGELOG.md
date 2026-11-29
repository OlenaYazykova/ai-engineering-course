# MCP prompts changelog

The descriptions of the tools of the MCP server (`tools-<version>.json`: for every tool its description and the
description of every argument) and the resource `agro://metrics` (`metrics-<version>.md`). The server
(`agro/mcp_server/server.py`) puts them into `tools/list` and `resources/read` when it starts and refuses to start
when a tool or an argument has no description or the file describes one that does not exist. The version is
`AGRO_MCP_TOOLS` (default `v1`). Changes are measured on the dev tasks, like the prompts of the agent.

## v1

list_fields, get_field_metric, get_group_metric, get_bulletin_facts — when to call, when not, the format of every
argument with an example, what the tool returns and which errors (403 / 404 / 422). get_bulletin_facts says that
the facts were extracted automatically in homework 1 and may be incomplete: for the exact wording, for questions about the
content of a bulletin and for summaries over many bulletins, search_bulletins. `metrics-v1.md`: the metrics and their units, ERA5-Land moisture in mm as the
total water of the layer (not the productive reserves), the norm of a field and of a group.
