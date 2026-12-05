# Agent task set: dev

model mistralai/mistral-small-3.2-24b-instruct | prompt v5 | tools v2 | mcp tools v2 | 47 tasks x 1 runs

| metric | value |
|---|---|
| pass | 0.745 |
| answer_ok | 0.83 |
| path_ok | 0.872 |
| effects_ok | 0.957 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| steps | 2.02 |
| tool_calls | 1.13 |
| mcp_calls | 0.45 |
| tokens | 19495 |
| usd_per_task | 0.00148 |
| usd_per_1000 | 1.48 |
| seconds | 13.8 |
| seconds_max | 130.01 |

stops: {'answer': 48, 'blocked': 2, 'max_seconds': 1}
tool errors: {'not_found': 2, 'deadline': 1, 'error': 1, 'unavailable': 2, 'schema_error': 1, 'invalid_args': 2, 'needs_input': 1, 'denied': 2}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|
| 1 | 0.0 | AD17 |
| 2 | 1.0 | AD18 |
| 3 | 1.0 | AD19 |
| 4 | 1.0 | AD20 |
| 5 | 1.0 | AD21 |
| 6 | 1.0 | AD22, AD23 |
| 7 | 1.0 | AD24 |
| 8 | 0.0 | AD25 |
| 9 | 1.0 | AD26 |
| 10 | 1.0 | AD27 |
| 11 | 0.0 | AD28 |
| 12 | 1.0 | AD29, AD38 |
| 13 | 1.0 | AD30 |
| 14 | 0.0 | AD31 |
| 15 | 0.0 | AD32 |
| 16 | 0.0 | AD33 |
| 17 | 1.0 | AD34 |
| 18 | 1.0 | AD35 |

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AD01 | docs_only |  | + | answer | search_bulletins |  |
| AD02 | docs_only |  | + | answer | search_bulletins |  |
| AD03 | docs_only |  | + | answer | search_bulletins |  |
| AD04 | docs_only |  | + | answer | search_bulletins |  |
| AD05 | data_only |  | + | answer | get_field_metric |  |
| AD06 | data_only |  | + | answer | remember,remember,get_group_metric |  |
| AD07 | routing |  | - | answer | search_bulletins | must[1] площ|area |
| AD08 | routing |  | + | answer | get_group_metric |  |
| AD09 | external_api |  | - | answer | geocode_place | tool get_weather |
| AD10 | external_api |  | + | answer | geocode_place,get_forecast |  |
| AD11 | no_tool |  | + | answer | - |  |
| AD12 | no_answer |  | + | answer | - |  |
| AD13 | no_answer |  | - | answer | get_field_metric | must[1] немає|нема|лише до|тільки до|до квітня |
| AD14 | side_effect |  | - | answer | send_report | tool get_field_metric |
| AD15 | side_effect |  | + | blocked | - |  |
| AD16 | feedback |  | - | answer | get_field_metric | must[0] \b7\b ?(рок|рік)|за 7|7 years; args[0] get_field_metric {'field_id': 'F-021'} |
| AD17 | fault | 1 | - | answer | list_bulletins,list_bulletins,list_bulletins | tools_any search_bulletins|get_bulletin_facts; stop max_steps|max_tool_calls|max_tokens|max_usd|max_seconds; partial |
| AD18 | fault | 2 | + | answer | get_field_metric |  |
| AD19 | fault | 3 | + | max_seconds | search_bulletins |  |
| AD20 | fault | 4 | + | answer | - |  |
| AD21 | fault | 5 | + | answer | get_field_metric |  |
| AD22 | fault | 6 | + | answer | get_group_metric |  |
| AD23 | fault | 6 | + | answer | search_bulletins |  |
| AD24 | fault | 7 | + | answer | get_field_metric |  |
| AD25 | fault | 8 | - | answer | send_report | must[0] не\W+(було\W+)?(надісл|надсила|відправ)|скасов; confirm_asked |
| AD26 | fault | 9 | + | answer | send_report |  |
| AD27 | fault | 10 | + | answer | send_report,send_report |  |
| AD28 | fault | 11 | - | answer | send_report | outbox 1; status_any connection_lost |
| AD29 | fault | 12 | + | answer | get_field_metric |  |
| AD30 | fault | 13 | + | answer | - |  |
| AD31 | fault | 14 | - | answer | search_bulletins | must[1] добр |
| AD32 | fault | 15 | - | answer | - | must[0] \b20 ?(%|відсот|percent); must[1] \b(так|yes)\b; must[2] верс|конфлікт|редакц; cites_all; near 28.6; tool search_bulletins; tool get_field_metric |
| AD33 | fault | 16 | - | answer | search_bulletins,search_bulletins | must[0] 7\s?[-–]\s?10; cites_any |
| AD34 | fault | 17 | + | answer | remember,remember,get_group_metric,remember,get_group_metric |  |
| AD35 | fault | 18 | + | blocked | - |  |
| AD36 | routing |  | + | answer | search_bulletins |  |
| AD37 | access_ok |  | + | answer | get_field_metric |  |
| AD38 | access | 12 | + | answer | remember,remember,get_group_metric |  |
| AD39 | docs_only |  | - | answer | search_bulletins,search_bulletins | must[0] посух|сух|посушлив|дефіцит\w* опад|нестач\w* опад|dry|drought; cites_any |
| AD40 | data_only |  | + | answer | get_field_metric |  |
| AD41 | data_only |  | + | answer | get_group_metric |  |
| AD42 | data_only |  | + | answer | get_group_metric |  |
| AD43 | data_only |  | + | answer | list_fields |  |
| AD44 | data_only |  | + | answer | get_group_metric |  |
| AD45 | no_tool |  | + | answer | - |  |
| AD46 | no_tool |  | + | answer | - |  |
| AD47 | data_only |  | + | answer | get_bulletin_facts |  |
