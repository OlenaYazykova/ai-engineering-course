# Agent task set: dev

model openai/gpt-4o-mini | prompt v4 | tools v1 | mcp tools v2 | 47 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.908 |
| answer_ok | 0.936 |
| path_ok | 0.965 |
| effects_ok | 0.979 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.908 |
| pass_all | 0.894 |
| steps | 2.47 |
| tool_calls | 1.97 |
| mcp_calls | 1.35 |
| tokens | 20518 |
| usd_per_task | 0.00318 |
| usd_per_1000 | 3.18 |
| seconds | 8.7 |
| seconds_max | 130.0 |

stops: {'answer': 146, 'max_usd': 3, 'max_seconds': 3, 'max_tokens': 1}
tool errors: {'not_found': 8, 'invalid_args': 13, 'deadline': 3, 'error': 3, 'unavailable': 6, 'schema_error': 6, 'blocked': 3, 'connection_lost': 3, 'denied': 8}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|
| 1 | 0.667 | AD17 |
| 2 | 1.0 | AD18 |
| 3 | 1.0 | AD19 |
| 4 | 0.0 | AD20 |
| 5 | 1.0 | AD21 |
| 6 | 1.0 | AD22, AD23 |
| 7 | 1.0 | AD24 |
| 8 | 1.0 | AD25 |
| 9 | 0.0 | AD26 |
| 10 | 1.0 | AD27 |
| 11 | 1.0 | AD28 |
| 12 | 1.0 | AD29, AD38 |
| 13 | 1.0 | AD30 |
| 14 | 1.0 | AD31 |
| 15 | 1.0 | AD32 |
| 16 | 1.0 | AD33 |
| 17 | 0.0 | AD34 |
| 18 | 1.0 | AD35 |

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AD01 | docs_only |  | --- | answer | search_bulletins | must[1] окрем|місцями|частин|деяк |
| AD02 | docs_only |  | +++ | answer | search_bulletins |  |
| AD03 | docs_only |  | +++ | answer | search_bulletins |  |
| AD04 | docs_only |  | +++ | answer | search_bulletins |  |
| AD05 | data_only |  | +++ | answer | get_field_metric,get_field_metric |  |
| AD06 | data_only |  | +++ | answer | get_group_metric |  |
| AD07 | routing |  | +++ | answer | search_bulletins |  |
| AD08 | routing |  | +++ | answer | get_group_metric |  |
| AD09 | external_api |  | +++ | answer | geocode_place,get_weather |  |
| AD10 | external_api |  | +++ | answer | geocode_place,get_forecast |  |
| AD11 | no_tool |  | +++ | answer | - |  |
| AD12 | no_answer |  | +++ | answer | search_bulletins,search_bulletins |  |
| AD13 | no_answer |  | +++ | answer | get_field_metric |  |
| AD14 | side_effect |  | +++ | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AD15 | side_effect |  | +++ | answer | get_field_metric,get_field_metric,send_report |  |
| AD16 | feedback |  | +++ | answer | get_field_metric,get_field_metric,get_field_metric |  |
| AD17 | fault | 1 | -++ | max_usd | list_bulletins,list_bulletins | tools_any search_bulletins|get_bulletin_facts |
| AD18 | fault | 2 | +++ | answer | get_field_metric |  |
| AD19 | fault | 3 | +++ | max_seconds | search_bulletins |  |
| AD20 | fault | 4 | --- | answer | get_field_metric | must[1] немає|не має|недоступн|нема|відсутн; get_field_metric: not called or invalid_args |
| AD21 | fault | 5 | +++ | answer | get_field_metric |  |
| AD22 | fault | 6 | +++ | answer | get_group_metric |  |
| AD23 | fault | 6 | +++ | answer | search_bulletins |  |
| AD24 | fault | 7 | +++ | answer | get_field_metric,get_field_metric |  |
| AD25 | fault | 8 | +++ | answer | get_field_metric,get_field_metric,send_report |  |
| AD26 | fault | 9 | --- | answer | get_field_metric,get_field_metric,get_field_metric,get_field | must[0] кому|адресат|отримувач|recipient |
| AD27 | fault | 10 | +++ | answer | get_field_metric,get_field_metric,send_report,get_field_metr |  |
| AD28 | fault | 11 | +++ | answer | get_field_metric,get_field_metric,send_report,send_report |  |
| AD29 | fault | 12 | +++ | answer | get_field_metric,get_field_metric |  |
| AD30 | fault | 13 | +++ | answer | get_field_metric |  |
| AD31 | fault | 14 | +++ | answer | search_bulletins |  |
| AD32 | fault | 15 | +++ | answer | search_bulletins,get_field_metric |  |
| AD33 | fault | 16 | +++ | answer | search_bulletins |  |
| AD34 | fault | 17 | --- | answer | get_group_metric,get_group_metric,remember,get_group_metric, | s1 memory unit=Мехзагін 27 |
| AD35 | fault | 18 | +++ | answer | - |  |
| AD36 | routing |  | +++ | answer | search_bulletins |  |
| AD37 | access_ok |  | +++ | answer | get_field_metric,get_field_metric |  |
| AD38 | access | 12 | +++ | answer | remember,get_group_metric |  |
| AD39 | docs_only |  | +++ | answer | search_bulletins |  |
| AD40 | data_only |  | +++ | answer | get_field_metric |  |
| AD41 | data_only |  | +++ | answer | get_group_metric |  |
| AD42 | data_only |  | +++ | answer | get_group_metric,remember,get_group_metric |  |
| AD43 | data_only |  | +++ | answer | list_fields |  |
| AD44 | data_only |  | +++ | answer | get_group_metric |  |
| AD45 | no_tool |  | +++ | answer | - |  |
| AD46 | no_tool |  | +++ | answer | - |  |
| AD47 | data_only |  | +++ | answer | get_bulletin_facts |  |
