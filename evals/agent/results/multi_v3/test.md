# Agent task set: test

model openai/gpt-4o-mini | prompt v5 + orchestrator v3 | tools v2 | mcp tools v2 | 16 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.875 |
| answer_ok | 0.875 |
| path_ok | 0.979 |
| effects_ok | 1.0 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.875 |
| pass_all | 0.812 |
| steps | 3.0 |
| tool_calls | 1.17 |
| mcp_calls | 0.73 |
| tokens | 11348 |
| usd_per_task | 0.0018 |
| usd_per_1000 | 1.8 |
| seconds | 5.9 |
| seconds_max | 13.62 |

stops: {'answer': 48}
tool errors: {}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AT01 | docs_only |  | +++ | answer | search_bulletins |  |
| AT02 | docs_only |  | +++ | answer | search_bulletins |  |
| AT03 | docs_only |  | --- | answer | search_bulletins | must[1] 27 ?863 |
| AT04 | docs_only |  | +++ | answer | search_bulletins |  |
| AT05 | data_only |  | +++ | answer | get_field_metric |  |
| AT06 | data_only |  | +++ | answer | get_field_metric |  |
| AT07 | routing |  | +++ | answer | search_bulletins |  |
| AT08 | routing |  | +++ | answer | get_group_metric |  |
| AT36 | routing |  | +++ | answer | search_bulletins |  |
| AT39 | docs_only |  | +++ | answer | search_bulletins |  |
| AT40 | data_only |  | +-- | answer | get_field_metric |  |
| AT41 | data_only |  | -++ | answer | get_group_metric | near 39.7; near 54.3; args[0] get_group_metric {'metric': 'moisture_0-20', 'district': 'Тальнівський район', 'crop': 'Соняшник'} |
| AT42 | data_only |  | +++ | answer | get_group_metric |  |
| AT43 | data_only |  | +++ | answer | list_fields |  |
| AT44 | data_only |  | +++ | answer | get_group_metric |  |
| AT47 | data_only |  | +++ | answer | get_bulletin_facts |  |
