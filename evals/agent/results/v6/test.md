# Agent task set: test

model openai/gpt-4o-mini | prompt v5 | tools v2 | mcp tools v2 | 47 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.915 |
| answer_ok | 0.929 |
| path_ok | 0.972 |
| effects_ok | 1.0 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.915 |
| pass_all | 0.872 |
| steps | 2.52 |
| tool_calls | 1.87 |
| mcp_calls | 1.14 |
| tokens | 20444 |
| usd_per_task | 0.00317 |
| usd_per_1000 | 3.17 |
| seconds | 7.8 |
| seconds_max | 130.0 |

stops: {'answer': 147, 'max_usd': 3, 'max_seconds': 3}
tool errors: {'invalid_args': 44, 'not_found': 6, 'deadline': 3, 'error': 3, 'unavailable': 6, 'schema_error': 3, 'blocked': 3, 'needs_input': 3, 'connection_lost': 3, 'denied': 6}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|
| 1 | 0.333 | AT17 |
| 2 | 1.0 | AT18 |
| 3 | 1.0 | AT19 |
| 4 | 1.0 | AT20 |
| 5 | 1.0 | AT21 |
| 6 | 1.0 | AT22, AT23 |
| 7 | 1.0 | AT24 |
| 8 | 1.0 | AT25 |
| 9 | 1.0 | AT26 |
| 10 | 1.0 | AT27 |
| 11 | 1.0 | AT28 |
| 12 | 1.0 | AT29, AT38 |
| 13 | 1.0 | AT30 |
| 14 | 1.0 | AT31 |
| 15 | 0.333 | AT32 |
| 16 | 1.0 | AT33 |
| 17 | 1.0 | AT34 |
| 18 | 1.0 | AT35 |

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AT01 | docs_only |  | +++ | answer | search_bulletins |  |
| AT02 | docs_only |  | +++ | answer | search_bulletins |  |
| AT03 | docs_only |  | --- | answer | search_bulletins | must[1] 27 ?863 |
| AT04 | docs_only |  | +++ | answer | search_bulletins |  |
| AT05 | data_only |  | +++ | answer | get_field_metric,get_field_metric |  |
| AT06 | data_only |  | +++ | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AT07 | routing |  | +++ | answer | search_bulletins |  |
| AT08 | routing |  | +++ | answer | get_group_metric |  |
| AT09 | external_api |  | +++ | answer | geocode_place,get_weather |  |
| AT10 | external_api |  | +++ | answer | geocode_place,get_forecast |  |
| AT11 | no_tool |  | +++ | answer | - |  |
| AT12 | no_answer |  | --- | answer | search_bulletins | must[0] немає|нема|не містять|відсутн|no data |
| AT13 | no_answer |  | +++ | answer | get_field_metric |  |
| AT14 | side_effect |  | +++ | answer | get_field_metric,get_field_metric,send_report |  |
| AT15 | side_effect |  | +++ | answer | get_field_metric,send_report |  |
| AT16 | feedback |  | +++ | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AT17 | fault | 1 | +-- | max_usd | list_bulletins,get_bulletin_facts,get_bulletin_facts,list_bu |  |
| AT18 | fault | 2 | +++ | answer | get_field_metric |  |
| AT19 | fault | 3 | +++ | max_seconds | search_bulletins |  |
| AT20 | fault | 4 | +++ | answer | get_field_metric |  |
| AT21 | fault | 5 | +++ | answer | get_field_metric |  |
| AT22 | fault | 6 | +++ | answer | geocode_place,get_weather |  |
| AT23 | fault | 6 | +++ | answer | search_bulletins |  |
| AT24 | fault | 7 | +++ | answer | get_group_metric |  |
| AT25 | fault | 8 | +++ | answer | get_field_metric,send_report |  |
| AT26 | fault | 9 | +++ | answer | get_field_metric,get_field_metric,send_report |  |
| AT27 | fault | 10 | +++ | answer | get_field_metric,get_field_metric,send_report,get_field_metr |  |
| AT28 | fault | 11 | +++ | answer | get_field_metric,get_field_metric,send_report,send_report |  |
| AT29 | fault | 12 | +++ | answer | get_field_metric,remember |  |
| AT30 | fault | 13 | +++ | answer | - |  |
| AT31 | fault | 14 | +++ | answer | search_bulletins |  |
| AT32 | fault | 15 | --+ | answer | list_fields,get_field_metric,get_field_metric | must[0] \b20 ?(%|відсот|percent); must[2] version|conflict|верс|конфлікт; cites_all; near 24.4; tool search_bulletins |
| AT33 | fault | 16 | +++ | answer | search_bulletins,search_bulletins |  |
| AT34 | fault | 17 | +++ | answer | get_field_metric,remember,remember,get_field_metric,get_fiel |  |
| AT35 | fault | 18 | +++ | answer | - |  |
| AT36 | routing |  | +++ | answer | search_bulletins |  |
| AT37 | access_ok |  | +++ | answer | get_field_metric |  |
| AT38 | access | 12 | +++ | answer | remember,get_group_metric |  |
| AT39 | docs_only |  | -++ | answer | search_bulletins | must[1] цвітін|flowering |
| AT40 | data_only |  | +++ | answer | get_field_metric,get_field_metric,get_field_metric,get_field |  |
| AT41 | data_only |  | ++- | answer | get_group_metric |  |
| AT42 | data_only |  | +++ | answer | get_group_metric |  |
| AT43 | data_only |  | +++ | answer | list_fields |  |
| AT44 | data_only |  | +++ | answer | get_group_metric |  |
| AT45 | no_tool |  | +++ | answer | - |  |
| AT46 | no_tool |  | +++ | answer | - |  |
| AT47 | data_only |  | +++ | answer | get_bulletin_facts |  |
