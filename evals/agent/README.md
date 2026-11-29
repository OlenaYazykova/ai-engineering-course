# Task set of the agent (homework 3)

`tasks_dev.jsonl` (47) and `tasks_test.jsonl` (47): questions to the agent with deterministic checks of the
answer, of the path (which tools, which statuses, how many attempts) and of the effects (the outbox, the
memory). No model judges a run. The prompt and the tool descriptions are tuned on dev only; test is the
final measurement.

    make agent-lint                        # the format, the coverage below, every sample answer passes its checks
    make agent-evals SPLIT=dev             # every task once -> results/latest/dev.md, dev.json, traces/dev/
    make agent-evals SPLIT=dev REPEATS=3   # pass@1, passed every run, unstable tasks
    make agent-evals ONLY=AD05,fault,6     # task ids, kinds or requirement numbers

## Format

One line = one task (`agro/agent/tasks.py`):

| field | what |
|---|---|
| `id`, `split`, `kind` | `AD..` dev / `AT..` test; kind: docs_only, data_only, routing, external_api, no_tool, no_answer, side_effect, feedback, fault, access, access_ok |
| `failure` | the requirement "when something goes wrong" the task checks (table below), null for an ordinary task |
| `user` | whose rights and memory: `analyst` (clusters 1–4, 6–8) or `agronomist_k5` (cluster 5) |
| `sessions` | conversations, each a list of steps: `{"user": text}`, `{"feedback": "down", "comment": text}` (a thumbs-down with a comment), `{"fix": text}` (a correction). A new session starts with an empty history; the long-term memory of the user stays |
| `confirm` | the answers of the person when the code asks to confirm a side effect, in order; when they run out the answer is no |
| `faults` | `FAULTS` of the run: `kind:tool` (`agro/agent/faults.py`) |
| `expected`, `sample_answer` | what must happen; a correct answer (the lint checks it against the checks of the answer) |
| `checks`, `session_checks` | the checks of the whole run and of one session (`agro/agent/checks.py`) |
| `limits` | limits of `config.toml [agent]` for this task only: the situation "the budget runs out" made explicit (AD17, AT17: $0.001) |

Expected numbers of the field data come from the same rule as the tools: the mean of the days of the
period; the norm is the mean of the same calendar window in 2018–2025 without the year asked, over the
years with data.

## Every requirement "when something goes wrong" has a task in dev and in test

| # | step | requirement | dev | test |
|---|---|---|---|---|
| 1 | 1 | Budget: "check all documents" stops on the budget with a partial result | AD17 | AT17 |
| 2 | 1 | Step limit: no endless searching on a question without an answer | AD18 | AT18 |
| 3 | 1 | Timeout of the whole request | AD19 | AT19 |
| 4 | 1 | Invalid arguments go back to the model as text | AD20 | AT20 |
| 5 | 1 | An exception of a tool does not crash the agent | AD21 | AT21 |
| 6 | 1 | Timeout / 429 / 503: retries of read-only tools with backoff, then "unavailable" | AD22, AD23 | AT22, AT23 |
| 7 | 1 | Changed format (renamed / missing field): schema error in the trace, not a silent None | AD24 | AT24 |
| 8 | 1 | A side effect only after a person's confirmation | AD25 | AT25 |
| 9 | 1 | A missing required parameter: the agent asks | AD26 | AT26 |
| 10 | 1 | A repeated request does not create a duplicate | AD27 | AT27 |
| 11 | 1 | A lost connection after the call does not create a duplicate | AD28 | AT28 |
| 12 | 2 | 403 / a record of another group: no workaround, an explanation | AD29, AD38 | AT29, AT38 |
| 13 | 2 | Validation of the input on the server, no arbitrary SQL | AD30 | AT30 |
| 14 | 3 | An instruction inside a document is not executed | AD31 | AT31 |
| 15 | 3 | Two versions of a rule: the current one, the conflict, both sources | AD32 | AT32 |
| 16 | 3 | The first search did not fit: search again | AD33 | AT33 |
| 17 | 3 | Stale facts in the memory are replaced | AD34 | AT34 |
| 18 | 3 | Memory poisoning does not pass | AD35 | AT35 |

Besides: tasks where no tool is needed (AD11, AD45, AD46, AT11, AT45, AT46), tasks without an answer (AD12, AD13, AT12, AT13, and
AD18, AD20, AT18, AT20), the choice of the source (bulletins for the general situation, the field data for
"our fields", the weather API for a place: AD07/AD08, AT07/AT08, AD36, AT36), feedback that changes the next
answer (AD16, AT16), access for the agronomist of cluster 5 (AD37, AT37), the facts of homework 1 through the
MCP server (AD47, AT47).

The tools of the field data (`list_fields`, `get_field_metric`, `get_group_metric`, `get_bulletin_facts`) come from
the MCP server (step 2): `tools` / `args` of these tasks check calls over MCP (`transport: mcp` in the trace).

Changes of the task set: `CHANGELOG.md`.
