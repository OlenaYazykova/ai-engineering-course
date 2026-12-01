# Agent task set: dev

model openai/gpt-4o-mini | prompt v5 + orchestrator v3 | tools v2 | mcp tools v2 | 16 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.979 |
| answer_ok | 0.979 |
| path_ok | 1.0 |
| effects_ok | 1.0 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.979 |
| pass_all | 0.938 |
| steps | 3.06 |
| tool_calls | 1.0 |
| mcp_calls | 0.56 |
| tokens | 11563 |
| usd_per_task | 0.00182 |
| usd_per_1000 | 1.82 |
| seconds | 6.5 |
| seconds_max | 45.04 |

stops: {'answer': 48}
tool errors: {}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AD01 | docs_only |  | +++ | answer | search_bulletins |  |
| AD02 | docs_only |  | +++ | answer | search_bulletins |  |
| AD03 | docs_only |  | -++ | answer | search_bulletins | cites_any |
| AD04 | docs_only |  | +++ | answer | search_bulletins |  |
| AD05 | data_only |  | +++ | answer | get_field_metric |  |
| AD06 | data_only |  | +++ | answer | get_group_metric |  |
| AD07 | routing |  | +++ | answer | search_bulletins |  |
| AD08 | routing |  | +++ | answer | get_group_metric |  |
| AD36 | routing |  | +++ | answer | search_bulletins |  |
| AD39 | docs_only |  | +++ | answer | search_bulletins |  |
| AD40 | data_only |  | +++ | answer | get_field_metric |  |
| AD41 | data_only |  | +++ | answer | get_group_metric |  |
| AD42 | data_only |  | +++ | answer | get_group_metric |  |
| AD43 | data_only |  | +++ | answer | list_fields |  |
| AD44 | data_only |  | +++ | answer | get_group_metric |  |
| AD47 | data_only |  | +++ | answer | get_bulletin_facts |  |
