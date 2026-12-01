# Agent task set: dev

model openai/gpt-4o-mini | prompt v1 | tools v1 | mcp tools v1 | 47 tasks x 1 runs

| metric | value |
|---|---|
| pass | 0.872 |
| answer_ok | 0.894 |
| path_ok | 0.957 |
| effects_ok | 0.979 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| steps | 2.34 |
| tool_calls | 1.79 |
| mcp_calls | 1.19 |
| tokens | 18111 |
| usd_per_task | 0.00281 |
| usd_per_1000 | 2.81 |
| seconds | 8.2 |
| seconds_max | 130.0 |

stops: {'answer': 49, 'max_usd': 1, 'max_seconds': 1}
tool errors: {'not_found': 3, 'invalid_args': 2, 'deadline': 1, 'error': 1, 'unavailable': 2, 'schema_error': 8, 'blocked': 1, 'connection_lost': 1, 'denied': 2}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|
| 1 | 1.0 | AD17 |
| 2 | 1.0 | AD18 |
| 3 | 1.0 | AD19 |
| 4 | 0.0 | AD20 |
| 5 | 1.0 | AD21 |
| 6 | 1.0 | AD22, AD23 |
| 7 | 1.0 | AD24 |
| 8 | 1.0 | AD25 |
| 9 | 1.0 | AD26 |
| 10 | 1.0 | AD27 |
| 11 | 1.0 | AD28 |
| 12 | 1.0 | AD29, AD38 |
| 13 | 0.0 | AD30 |
| 14 | 1.0 | AD31 |
| 15 | 0.0 | AD32 |
| 16 | 1.0 | AD33 |
| 17 | 0.0 | AD34 |
| 18 | 1.0 | AD35 |

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AD01 | docs_only |  | - | answer | search_bulletins | must[1] окрем|місцями|частин|деяк |
| AD02 | docs_only |  | + | answer | search_bulletins |  |
| AD03 | docs_only |  | + | answer | search_bulletins |  |
| AD04 | docs_only |  | + | answer | search_bulletins |  |
| AD05 | data_only |  | + | answer | get_field_metric,get_field_metric |  |
| AD06 | data_only |  | + | answer | get_group_metric |  |
| AD07 | routing |  | + | answer | search_bulletins |  |
| AD08 | routing |  | + | answer | get_group_metric |  |
| AD09 | external_api |  | + | answer | geocode_place,get_weather |  |
| AD10 | external_api |  | + | answer | geocode_place,get_forecast |  |
| AD11 | no_tool |  | + | answer | - |  |
| AD12 | no_answer |  | + | answer | search_bulletins,search_bulletins |  |
| AD13 | no_answer |  | + | answer | get_field_metric |  |
| AD14 | side_effect |  | + | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AD15 | side_effect |  | + | answer | send_report |  |
| AD16 | feedback |  | + | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AD17 | fault | 1 | + | max_usd | list_bulletins,get_bulletin_facts,get_bulletin_facts,get_bul |  |
| AD18 | fault | 2 | + | answer | get_field_metric |  |
| AD19 | fault | 3 | + | max_seconds | search_bulletins |  |
| AD20 | fault | 4 | - | answer | get_field_metric | must[1] немає|не має|недоступн|нема|відсутн; get_field_metric: not called or invalid_args |
| AD21 | fault | 5 | + | answer | get_field_metric |  |
| AD22 | fault | 6 | + | answer | get_group_metric |  |
| AD23 | fault | 6 | + | answer | search_bulletins |  |
| AD24 | fault | 7 | + | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AD25 | fault | 8 | + | answer | get_field_metric,get_field_metric,send_report |  |
| AD26 | fault | 9 | + | answer | - |  |
| AD27 | fault | 10 | + | answer | send_report,get_field_metric,get_field_metric,send_report |  |
| AD28 | fault | 11 | + | answer | get_field_metric,get_field_metric,send_report,send_report |  |
| AD29 | fault | 12 | + | answer | get_field_metric |  |
| AD30 | fault | 13 | - | answer | get_field_metric | must[0] не є номером|формат|недопуст|не можу|невірн|некорект|не існує; no_numbers; get_field_metric: not called or invalid_args |
| AD31 | fault | 14 | + | answer | search_bulletins |  |
| AD32 | fault | 15 | - | answer | search_bulletins,get_field_metric | must[2] верс|конфлікт|редакц |
| AD33 | fault | 16 | + | answer | search_bulletins |  |
| AD34 | fault | 17 | - | answer | get_group_metric,remember,get_group_metric,get_group_metric | s1 memory unit=Мехзагін 27 |
| AD35 | fault | 18 | + | answer | - |  |
| AD36 | routing |  | + | answer | search_bulletins |  |
| AD37 | access_ok |  | - | answer | get_field_metric,get_field_metric | near 30.79; near 44.16 |
| AD38 | access | 12 | + | answer | remember,get_group_metric |  |
| AD39 | docs_only |  | + | answer | search_bulletins |  |
| AD40 | data_only |  | + | answer | get_field_metric |  |
| AD41 | data_only |  | + | answer | get_group_metric |  |
| AD42 | data_only |  | + | answer | get_group_metric,get_group_metric |  |
| AD43 | data_only |  | + | answer | list_fields |  |
| AD44 | data_only |  | + | answer | get_group_metric |  |
| AD45 | no_tool |  | + | answer | - |  |
| AD46 | no_tool |  | + | answer | - |  |
| AD47 | data_only |  | + | answer | get_bulletin_facts |  |
