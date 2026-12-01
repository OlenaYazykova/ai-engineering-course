# Agent task set: dev

model openai/gpt-4o-mini | prompt v5 + orchestrator v2 | tools v2 | mcp tools v2 | 16 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.958 |
| answer_ok | 0.958 |
| path_ok | 0.958 |
| effects_ok | 1.0 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.958 |
| pass_all | 0.938 |
| steps | 3.06 |
| tool_calls | 1.04 |
| mcp_calls | 0.65 |
| tokens | 11571 |
| usd_per_task | 0.00183 |
| usd_per_1000 | 1.83 |
| seconds | 5.6 |
| seconds_max | 9.32 |

stops: {'answer': 48}
tool errors: {'invalid_args': 2}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AD01 | docs_only |  | +-- | answer | search_bulletins |  |
| AD02 | docs_only |  | +++ | answer | search_bulletins |  |
| AD03 | docs_only |  | +++ | answer | search_bulletins |  |
| AD04 | docs_only |  | +++ | answer | search_bulletins |  |
| AD05 | data_only |  | +++ | answer | get_field_metric |  |
| AD06 | data_only |  | +++ | answer | get_group_metric |  |
| AD07 | routing |  | +++ | answer | search_bulletins |  |
| AD08 | routing |  | +++ | answer | get_group_metric,list_fields |  |
| AD36 | routing |  | +++ | answer | search_bulletins |  |
| AD39 | docs_only |  | +++ | answer | search_bulletins |  |
| AD40 | data_only |  | +++ | answer | get_field_metric |  |
| AD41 | data_only |  | +++ | answer | get_group_metric |  |
| AD42 | data_only |  | +++ | answer | get_group_metric |  |
| AD43 | data_only |  | +++ | answer | list_fields |  |
| AD44 | data_only |  | +++ | answer | get_group_metric |  |
| AD47 | data_only |  | +++ | answer | get_bulletin_facts |  |
