# Agent task set: dev

model openai/gpt-4o-mini | prompt v5 + orchestrator-v1.txt | tools v2 | mcp tools v2 | 16 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.812 |
| answer_ok | 0.812 |
| path_ok | 0.875 |
| effects_ok | 1.0 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.812 |
| pass_all | 0.812 |
| steps | 3.15 |
| tool_calls | 1.12 |
| mcp_calls | 0.62 |
| tokens | 12024 |
| usd_per_task | 0.0019 |
| usd_per_1000 | 1.9 |
| seconds | 6.0 |
| seconds_max | 16.81 |

stops: {'answer': 48}
tool errors: {'invalid_args': 3}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AD01 | docs_only |  | --- | answer | get_bulletin_facts | must[0] 80; tool search_bulletins; not tool get_bulletin_facts |
| AD02 | docs_only |  | +++ | answer | search_bulletins |  |
| AD03 | docs_only |  | +++ | answer | search_bulletins |  |
| AD04 | docs_only |  | +++ | answer | search_bulletins |  |
| AD05 | data_only |  | +++ | answer | get_field_metric,get_field_metric |  |
| AD06 | data_only |  | +++ | answer | get_group_metric |  |
| AD07 | routing |  | +++ | answer | search_bulletins |  |
| AD08 | routing |  | +++ | answer | get_group_metric |  |
| AD36 | routing |  | +++ | answer | search_bulletins |  |
| AD39 | docs_only |  | +++ | answer | search_bulletins |  |
| AD40 | data_only |  | --- | answer | get_field_metric | must[0] 34[.,]6|224[.,]6; must[1] 51[.,]1|237[.,][78] |
| AD41 | data_only |  | +++ | answer | get_group_metric |  |
| AD42 | data_only |  | +++ | answer | get_group_metric |  |
| AD43 | data_only |  | +++ | answer | list_fields |  |
| AD44 | data_only |  | +++ | answer | get_group_metric |  |
| AD47 | data_only |  | --- | answer | list_bulletins,search_bulletins | must[0] одес; must[1] херсон; must[2] запоріз; cites_any; tool get_bulletin_facts |
