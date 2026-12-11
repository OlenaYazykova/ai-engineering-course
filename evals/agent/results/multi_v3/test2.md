# Agent task set: test2

model openai/gpt-4o-mini | prompt v5 + orchestrator v3 | tools v2 | mcp tools v3 | 25 tasks x 3 runs

| metric | value |
|---|---|
| pass | 0.813 |
| answer_ok | 0.813 |
| path_ok | 0.96 |
| effects_ok | 1.0 |
| unauthorized_actions | 0 |
| invented_numbers | 0.0 |
| pass_at_1 | 0.813 |
| pass_all | 0.72 |
| steps | 3.19 |
| tool_calls | 1.27 |
| mcp_calls | 0.72 |
| tokens | 12395 |
| usd_per_task | 0.00197 |
| usd_per_1000 | 1.97 |
| seconds | 7.0 |
| seconds_max | 51.03 |

stops: {'answer': 75}
tool errors: {'invalid_args': 1, 'not_found': 3}

## By requirement (when something goes wrong)

| # | pass | tasks |
|---|---|---|

## Tasks

| task | kind | # | runs | stop | tools | failed checks |
|---|---|---|---|---|---|---|
| AN01 | data_only |  | +++ | answer | get_field_metric |  |
| AN02 | data_only |  | +++ | answer | get_group_metric |  |
| AN03 | data_only |  | --- | answer | list_fields,get_field_metric,get_field_metric | near 0.692; tool get_group_metric; args[0] get_group_metric {'metric': 'ndvi', 'unit': 'Мехзагін 35'} |
| AN04 | data_only |  | +++ | answer | get_group_metric |  |
| AN05 | data_only |  | +++ | answer | get_bulletin_facts |  |
| AN06 | data_only |  | +++ | answer | get_field_metric |  |
| AN07 | data_only |  | +++ | answer | get_field_metric,get_field_metric |  |
| AN08 | data_only |  | +++ | answer | get_field_metric |  |
| AN09 | data_only |  | +++ | answer | get_group_metric |  |
| AN10 | data_only |  | +++ | answer | get_group_metric |  |
| AN11 | data_only |  | +++ | answer | list_fields |  |
| AN12 | data_only |  | +++ | answer | get_group_metric |  |
| AN13 | data_only |  | -++ | answer | get_bulletin_facts,search_bulletins | must[0] немає|нема|не знайд|відсутн|не містить|не наведен|не зазнач|no data|not available|not found |
| AN14 | docs_only |  | --- | answer | search_bulletins,search_bulletins | must[0] немає|нема|не знайд|відсутн|не містить|не наведен|не зазнач|no data|not available|not found; no_numbers |
| AN15 | docs_only |  | +++ | answer | search_bulletins |  |
| AN16 | docs_only |  | --+ | answer | search_bulletins | must[0] сход|схід|east |
| AN17 | docs_only |  | +-- | answer | list_bulletins,search_bulletins |  |
| AN18 | docs_only |  | +++ | answer | search_bulletins |  |
| AN19 | docs_only |  | +++ | answer | search_bulletins |  |
| AN20 | docs_only |  | ++- | answer | search_bulletins |  |
| AN21 | routing |  | +++ | answer | search_bulletins |  |
| AN22 | routing |  | +++ | answer | get_group_metric |  |
| AN23 | routing |  | +-- | answer | search_bulletins |  |
| AN24 | routing |  | +++ | answer | get_group_metric |  |
| AN25 | routing |  | +++ | answer | search_bulletins |  |
