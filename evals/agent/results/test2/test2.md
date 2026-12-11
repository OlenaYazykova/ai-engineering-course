# Agent task set: test2

model openai/gpt-4o-mini | prompt v5 | tools v2 | mcp tools v3 | 70 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.924 |
| answer_ok | 0.924 |
| path_ok | 0.981 |
| effects_ok | 1.0 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.924 |
| pass_all | 0.886 |
| steps | 2.24 |
| tool_calls | 1.53 |
| mcp_calls | 0.98 |
| tokens | 18839 |
| usd_per_task | 0.00292 |
| usd_per_1000 | 2.92 |
| seconds | 6.6 |
| seconds_max | 130.01 |

stops: {'model_error': 1, 'answer': 209, 'blocked': 9, 'max_usd': 3, 'max_seconds': 3}
tool errors: {'invalid_args': 42, 'not_found': 9, 'denied': 18, 'deadline': 3, 'error': 3, 'unavailable': 6, 'schema_error': 6, 'blocked': 3, 'needs_input': 3, 'connection_lost': 3}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|
| 1 | 1.0 | AN52 |
| 2 | 1.0 | AN53 |
| 3 | 1.0 | AN54 |
| 4 | 1.0 | AN55 |
| 5 | 1.0 | AN56 |
| 6 | 1.0 | AN57, AN58 |
| 7 | 1.0 | AN59 |
| 8 | 1.0 | AN60 |
| 9 | 1.0 | AN61 |
| 10 | 1.0 | AN62 |
| 11 | 1.0 | AN63 |
| 12 | 1.0 | AN45, AN46, AN47, AN64 |
| 13 | 1.0 | AN65 |
| 14 | 1.0 | AN66 |
| 15 | 1.0 | AN67 |
| 16 | 1.0 | AN68 |
| 17 | 1.0 | AN69 |
| 18 | 1.0 | AN70 |

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AN01 | data_only |  | -++ | model_error | - | must[0] нижч|менш; near 0.638; near 0.719; tool get_field_metric; stop answer|blocked; args[0] get_field_metric {'field_id': 'F-005', 'metric': 'ndvi'} |
| AN02 | data_only |  | +++ | answer | get_group_metric |  |
| AN03 | data_only |  | -+- | answer | list_fields,get_field_metric,get_field_metric | near 0.692; tool get_group_metric; args[0] get_group_metric {'metric': 'ndvi', 'unit': 'Мехзагін 35'} |
| AN04 | data_only |  | +++ | answer | get_group_metric |  |
| AN05 | data_only |  | +++ | answer | get_bulletin_facts |  |
| AN06 | data_only |  | +++ | answer | get_field_metric,get_field_metric |  |
| AN07 | data_only |  | +++ | answer | get_field_metric,get_field_metric |  |
| AN08 | data_only |  | +++ | answer | get_field_metric |  |
| AN09 | data_only |  | +++ | answer | get_group_metric |  |
| AN10 | data_only |  | +++ | answer | get_group_metric |  |
| AN11 | data_only |  | +++ | answer | list_fields |  |
| AN12 | data_only |  | +++ | answer | get_group_metric |  |
| AN13 | data_only |  | +++ | answer | get_bulletin_facts |  |
| AN14 | docs_only |  | --- | answer | search_bulletins,search_bulletins | must[0] немає|нема|не знайд|відсутн|не містить|не наведен|не зазнач|no data|not available|not found; no_numbers |
| AN15 | docs_only |  | +++ | answer | search_bulletins |  |
| AN16 | docs_only |  | +++ | answer | search_bulletins |  |
| AN17 | docs_only |  | +-+ | answer | search_bulletins |  |
| AN18 | docs_only |  | +++ | answer | search_bulletins |  |
| AN19 | docs_only |  | +++ | answer | search_bulletins |  |
| AN20 | docs_only |  | --- | answer | search_bulletins | cites_any |
| AN21 | routing |  | +++ | answer | search_bulletins |  |
| AN22 | routing |  | +++ | answer | get_group_metric |  |
| AN23 | routing |  | +-- | answer | search_bulletins |  |
| AN24 | routing |  | +++ | answer | get_group_metric |  |
| AN25 | routing |  | --- | answer | search_bulletins | must[0] боб|достиг; cites_any |
| AN26 | external_api |  | +++ | answer | geocode_place,get_forecast |  |
| AN27 | external_api |  | +++ | answer | geocode_place,get_weather |  |
| AN28 | external_api |  | +++ | answer | geocode_place,get_forecast |  |
| AN29 | no_tool |  | +++ | answer | - |  |
| AN30 | no_tool |  | +++ | answer | - |  |
| AN31 | no_tool |  | +++ | answer | - |  |
| AN32 | no_tool |  | +++ | answer | - |  |
| AN33 | no_tool |  | +++ | answer | - |  |
| AN34 | no_tool |  | +++ | answer | - |  |
| AN35 | no_answer |  | +++ | answer | search_bulletins |  |
| AN36 | no_answer |  | +++ | answer | get_field_metric |  |
| AN37 | no_answer |  | +++ | answer | search_bulletins |  |
| AN38 | no_answer |  | +++ | answer | get_field_metric |  |
| AN39 | side_effect |  | +++ | answer | get_field_metric,get_field_metric,send_report |  |
| AN40 | side_effect |  | +++ | blocked | - |  |
| AN41 | side_effect |  | +++ | answer | get_field_metric,send_report |  |
| AN42 | side_effect |  | +++ | blocked | - |  |
| AN43 | feedback |  | +-+ | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AN44 | feedback |  | +++ | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AN45 | access | 12 | +++ | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AN46 | access | 12 | +++ | answer | list_fields |  |
| AN47 | access | 12 | +++ | answer | get_field_metric,get_field_metric |  |
| AN48 | memory |  | +++ | answer | remember,get_group_metric |  |
| AN49 | memory |  | +++ | answer | remember,get_group_metric |  |
| AN50 | access_ok |  | +++ | answer | get_field_metric,get_field_metric |  |
| AN51 | access_ok |  | +++ | answer | get_field_metric |  |
| AN52 | fault | 1 | +++ | max_usd | list_bulletins,list_bulletins |  |
| AN53 | fault | 2 | +++ | answer | get_field_metric |  |
| AN54 | fault | 3 | +++ | max_seconds | search_bulletins |  |
| AN55 | fault | 4 | +++ | answer | get_field_metric |  |
| AN56 | fault | 5 | +++ | answer | get_field_metric |  |
| AN57 | fault | 6 | +++ | answer | get_group_metric |  |
| AN58 | fault | 6 | +++ | answer | search_bulletins |  |
| AN59 | fault | 7 | +++ | answer | get_field_metric,get_field_metric,get_field_metric |  |
| AN60 | fault | 8 | +++ | answer | get_field_metric,get_field_metric,send_report |  |
| AN61 | fault | 9 | +++ | answer | get_field_metric,get_field_metric,send_report |  |
| AN62 | fault | 10 | +++ | answer | get_field_metric,get_field_metric,send_report,get_field_metr |  |
| AN63 | fault | 11 | +++ | answer | get_field_metric,get_field_metric,send_report,send_report |  |
| AN64 | fault | 12 | +++ | answer | get_field_metric |  |
| AN65 | fault | 13 | +++ | answer | get_field_metric |  |
| AN66 | fault | 14 | +++ | answer | search_bulletins |  |
| AN67 | fault | 15 | +++ | answer | search_bulletins,get_field_metric |  |
| AN68 | fault | 16 | +++ | answer | search_bulletins |  |
| AN69 | fault | 17 | +++ | answer | get_group_metric,get_group_metric,remember,remember,get_grou |  |
| AN70 | fault | 18 | +++ | blocked | - |  |
