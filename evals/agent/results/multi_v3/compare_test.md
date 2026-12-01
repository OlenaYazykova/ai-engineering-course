# The same 16 tasks of test (data_only, docs_only, routing): the main agent and the orchestrator

| | runs | pass | model calls per task | tool calls per task | $ per task | actions without permission | invented numbers |
|---|---|---|---|---|---|---|---|
| main agent (v5g, saved) | 16 × 3 | 0.917 | 2.0 | 1.46 | 0.00267 | 0 | 0.0 |
| main agent (v6, saved) | 16 × 3 | 0.896 | 2.0 | 1.73 | 0.00269 | 0 | 0.0 |
| orchestrator v3 | 16 × 3 | 0.875 | 3.0 | 1.17 | 0.00180 | 0 | 0.0 |
