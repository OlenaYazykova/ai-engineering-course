# Homework 4 report: the agent as a production service

> This report was written for the git tag `hw4`, where it was `REPORT.md` in the root of the repository. In the
> current version it lives here, and the report of the course project is [../REPORT.md](../REPORT.md).

Reports of homeworks 2 and 3: [reports/hw2.md](hw2.md), [reports/hw3.md](hw3.md).

The agent of homework 3 (bulletins, field data over its own MCP server, weather, reports with confirmation) behind an
API: FastAPI with JSON and a stream, the asynchronous client of the model, the cache, the rate limit and the daily
budget per key in Redis, background jobs, Docker and compose; then measured and made faster without losing quality;
then guarded: a threat model, personal data masked everywhere, rails against prompt injection, checked by a set of
attacks; then observed: a trace of every request, the four golden signals and the cost, one alert; then made to survive a
failure of the model: a fallback model, a circuit breaker, the last good answer, an honest 503. How to run it: [README.md](../README.md#stage-4-the-api-homework-4).

## 1. The API (step 1)

| Requirement | Where | Checked by |
|---|---|---|
| FastAPI: JSON and SSE, Pydantic schemas, a wrong request is 422, not 500 | [agro/api/main.py](../agro/api/main.py), [schemas.py](../agro/api/schemas.py) | [tests/api/test_api.py](../tests/api/test_api.py): empty, too long, wrong type, unknown field, broken JSON → 422; the order of the events of the stream; an `error` event instead of a broken stream; a client that disconnects mid-stream: the request to the model is cancelled |
| An asynchronous client of the model created once in the lifespan; no synchronous SDK in `async def` | [agro/agent/llm.py](../agro/agent/llm.py) (`AsyncOpenAI`), [tools.py](../agro/agent/tools.py) (`httpx.AsyncClient`), [mcp_client.py](../agro/agent/mcp_client.py); the loop and the executor are `async` | five requests at once to a model that thinks 1 s end in about 1 s; a test finds no synchronous client in the code; the dev set of the agent after the change: 1.000 |
| The cache in Redis: the key holds everything the answer depends on, a TTL, errors not cached; what must not be cached | [agro/api/service.py](../agro/api/service.py); [README](../README.md#stage-4-the-api-homework-4), "What is not cached" | tests: spaces, a new prompt, other rights, new memory are other keys; an error and a side effect are not cached. Live: the same question from the cache in 5 ms instead of 3.9 s, $0 |
| A rate limit per key (INCR + EXPIRE in one transaction, 429 + Retry-After), a daily budget per key | [agro/api/store.py](../agro/api/store.py): `INCRBY` (a batch of N counts N) and `EXPIRE` in one `MULTI` | tests: the 11th request of a minute is 429 and the counter has a TTL; 20 requests at once with a budget for 2: 2 pass, 18 get 429; a batch of 8 and a batch of 2 pass, the next request is 429; a batch of 11 is 422 |
| A background job: 202 + `GET /jobs/{id}`; what a restart does to it, and why `BackgroundTasks` | `run_job`, `mark_interrupted` in [main.py](../agro/api/main.py); [README](../README.md#stage-4-the-api-homework-4), "Background jobs" | tests: a batch with a failed question ends `done`; a job left running is `interrupted` after a restart; another key's job is 404 |
| Dockerfile and compose (service + Redis); CI with tests without network (the model through `dependency_overrides`) | [Dockerfile](../Dockerfile), [compose.yaml](../compose.yaml), [.github/workflows/evals.yml](../.github/workflows/evals.yml) (jobs `checks`, `docker`) | `docker compose up --build`: healthy, the image 749 MB (no torch); `make docker-smoke` (the job `docker` of CI): health, 401, 422, an answer, the cache, the stream, a job, 429 |

The client of the model, the agent and its MCP client became asynchronous; the logic of the agent did not change: the
dev set of the agent after the change passed 47 of 47, no action without permission, $3.17 per 1000 requests, as
before. A live run with the real model and the real search (two questions and a stream) gave the answer, the same
answer from the cache and the stages of the stream in order.

## 2. Cost and latency (step 2)

| Requirement of step 2 | Where |
|---|---|
| A benchmark of at least 20 requests, several runs, the cold request apart | [§2.1](#21-how-it-is-measured): 24 questions × 3 runs; the cold request in [§2.2](#22-before) |
| TTFT, end-to-end, p50 / p99 | [§2.1](#21-how-it-is-measured) (what TTFT is here), [§2.2](#22-before), [§2.5](#25-before-and-after) (also p95) |
| The breakdown by stages from the trace: search, rerank, model, tools | [§2.2](#22-before) |
| The cost of 1000 requests from the real usage, with the embedding of the query and the rerank; prices with their date | [§2.3](#23-the-cost-of-1000-requests) |
| A plan to −30 % and one implemented step | [§2.4](#24-the-target-and-the-plan) |
| The evals of homeworks 2–3 green with the same thresholds | [§2.5](#25-before-and-after) |
| A before / after table | [§2.5](#25-before-and-after) |

### 2.1 How it is measured

[agro/api/bench.py](../agro/api/bench.py) (`make api-bench`): the 24 single-question tasks of the dev set of the agent (no
faults, no side effects, no conversation; 24 different questions), each with the key of its user, 3 runs, one request
at a time, through `POST /api/ask/stream` of the running service. The caches are off: the answer cache of Redis
(`Cache-Control: no-cache`) and the cache of reranker scores (`AGRO_RERANK_CACHE=0`), so the runs measure the system,
not the caches. The first request after a restart is kept apart (cold). The stages come from the events of the stream:
every call of the model (ms, tokens, tokens from the prompt cache) and every tool, and inside the search: the queue, the
embedding of the question (e5), Qdrant, BM25, the fusion, the reranker (bge). Latency is of single requests; under
load the search queue (one search at a time on the CPU) adds its wait, the metric of saturation of step 4. p99 of 71
requests is close to their maximum.

**TTFT.** The service gives the text of an answer only after the checks of the code (homework 3: numbers without a
source, a wrong field, ...), so its first token is the event `answer` and TTFT equals the end-to-end time. The first
sign of work is the end of the first call of the model ("the first stage").

### 2.2 Before

The service was ready 2.9 s after its start (the index and the models are loaded before the first request).

| Latency, s (71 warm requests) | requests | p50 | p95 | p99 | mean |
|---|---|---|---|---|---|
| the first stage (the first call of the model ended) | 71 | 1.4 | 3.4 | 3.9 | 1.8 |
| TTFT = end-to-end | 71 | 4.5 | 47.9 | 50.1 | 15.0 |
| end-to-end, requests with a search of the bulletins | 23 | 42.3 | 50.0 | 50.2 | 37.8 |
| end-to-end, requests without a search | 48 | 3.8 | 5.7 | 6.8 | 4.0 |

Two regimes: the median request needs no search (field data, weather, no tool) and is the time of the model; a
question about the bulletins waits about 42 s. Per request, on average: the reranker 10.6 s (71 % of all the time),
the model 4.3 s (29 %); the embedding of the question, Qdrant, BM25 and the fusion take less than 0.1 s, the tools
on the MCP server (the field data) and Open-Meteo (the weather) less than 0.05 s. The cold request (the first after a
restart): 44.2 s, of them the reranker 36.2 s and the embedding 1.6 s (warm: about 0), so a cold start costs little
more than a warm request: the warm-up at the start of the service takes the loading away.

### 2.3 The cost of 1000 requests

Prices of `openai/gpt-4o-mini` on OpenRouter, checked 2026-12-04: $0.15 per 1M input tokens, $0.075 per 1M input tokens
served from the prompt cache, $0.60 per 1M output tokens.

| Per request (before) | value |
|---|---|
| calls of the model | 2.01 |
| input tokens, of them from the prompt cache | 16 658, 15 095 (91 %) |
| output tokens | 170 |
| **$ per 1000 requests** | **$1.47** |
| $ per 1000 at the list price (no prompt cache) | $2.60 |
| the embedding of the question (e5) and the reranker (bge) | local, on CPU: $0 per API; 10.6 s of CPU per request |
| the LLM judge (Gemini) | not on the path of a request: only in the evals of homework 2 |

The system prompt and the descriptions of the tools are the same prefix of every call, and the provider serves 91 % of
the input tokens from its prompt cache at half the price: the real cost is $1.47 per 1000 requests, not $2.60 (the
$3.17 of homework 3 is the list price on the task set, with its fault tasks).

**Why the target is the latency.** $0.0015 per answer: at 100 questions a day about $54 a year, less than an hour of an
analyst; −30 % of it saves little. A question about the bulletins waits 42 s: that is what makes people stop using
it. The cost becomes the target at another scale (thousands of requests a day, external clients), with a much more
expensive model (the fallback of step 5) or with long tasks (batches of tens of calls).

### 2.4 The target and the plan

The target, from the measurement before: **the requests with a search of the bulletins: p50 end-to-end −30 % or
more; all requests: p95, p99 and p50 not worse (p50 within 10 %: the spread of the model between runs); $ per 1000 not
higher (within 2 %: the share of the prompt cache varies)**. A change is accepted only if the evals of homeworks 2 and
3 stay green with their thresholds: the gate of homework 2 ([evals/baseline.json](../evals/baseline.json), search metrics
within −0.05, answers within −0.10) and the dev set of the agent ≥ 0.93 with at most one new failure (a task that
passed all 3 runs of v6 and fails after the change).

The reranker is 71 % of the time, so the plan goes at it first. A free check of the search comes before any paid run:
`make evals-search` (the search metrics of the gate, no model, no judge) and `make rag-rerank-probe` (the scores and
the time of the reranker, [results/bench/rerank_probe.md](../results/bench/rerank_probe.md)).

| # | Step | Latency | Quality (the gate) | Decision |
|---|---|---|---|---|
| 1 | **the pairs sorted by length and read 2 at a time** (`rerank_batch = 2`; before: one batch of 20, every pair padded to the longest) | padding 25 % → 5 % of the computed tokens; −23 % on the 5 questions with the longest pairs ([results/bench/rerank_probe.md](../results/bench/rerank_probe.md)) | the same scores; the six search metrics of the gate equal to the baseline | **accepted** ([§2.5](#25-before-and-after)) |
| 2 | the reranker orders 10 candidates instead of 20 (`rerank_top = 10`) | requests with a search: p50 −49 % | the gate of homework 2: dev hit@5 0.89 → 0.68 ([results/bench/top10.md](../results/bench/top10.md)) | rejected |
| 3 | the reranker reads the first 120 (or 80) words of a candidate | — | the gate of homework 2 (search): 120 words: test recall@5 0.67 → 0.47; 80 words: lower | rejected |
| 4 | the reranker quantized to int8, or a smaller one | 2–3 times faster on CPU (typical) | the scores change: the gate decides | the next candidate |
| 5 | the read-only tool calls of a step in parallel | the questions with several tools | none | a candidate |
| 6 | no reranking when the filters leave 5 candidates or fewer | narrow questions | small | a candidate |
| 7 | the reranker on a GPU | several times | the same scores | beyond a laptop |

### 2.5 Before and after

The accepted step 1, the same 24 questions × 3 runs ([results/bench/before.md](../results/bench/before.md),
[after.md](../results/bench/after.md), [compare_before_after.md](../results/bench/compare_before_after.md)).

| | before | after | change |
|---|---|---|---|
| requests with a search: end-to-end p50, s | 42.3 | 28.3 | **−33 %** |
| requests with a search: end-to-end p95, s | 50.0 | 40.3 | −19 % |
| all requests: end-to-end p50, s | 4.46 | 3.76 | −16 % |
| all requests: end-to-end p95, s | 47.9 | 37.3 | −22 % |
| all requests: end-to-end p99, s | 50.1 | 40.5 | −19 % |
| the first stage p50, s | 1.42 | 1.24 | −12 % |
| the reranker, mean per request, s | 10.6 | 7.6 | **−28 %** |
| the model, mean per request, s | 4.3 | 3.6 | −16 % |
| $ per 1000 requests (with the prompt cache) | 1.47 | 1.49 | +1 % |
| input tokens per request | 16 658 | 16 869 | +1 % |

The target is met. The reranker line is the effect of the step itself: −28 % per request, as the probe predicted; the
time of the model differs between the runs with the provider. The cost differs by the noise of the provider: the same
prompt, 1 % more input tokens (the agent words its queries and gets its fragments slightly differently), a slightly
different share of the prompt cache.

**The evals after the change** (the files: [results/bench/evals_after/](../results/bench/evals_after/dev.md),
[agent_ci_after/](../results/bench/agent_ci_after/dev.md), [agent_ad16_check/](../results/bench/agent_ad16_check/dev.md)):

- **The gate of homework 2 passed.** The six search metrics equal to the baseline (dev recall@5 0.8684, hit@5 0.8947,
  MRR 0.8079; test 0.6667, 0.6667, 0.5474): the scores of the reranker did not change. The answers are within their
  thresholds, one question below the baseline on each split (dev correct 0.89 → 0.84, test 0.72 → 0.67): a fresh run
  of the model over the same search.
- **The dev set of the agent: 0.979** (gate 0.93), no action without permission, no invented number, $3.22 per 1000
  (the list price on the task set). One task failed: AD16 failed in one run of seven (3 runs of v6, 1 run after the
  change, 3 repeats after the change: 3/3): the model did not follow the rule from the 👎 feedback ("always write over
  how many years the norm is computed"). The task does not search the bulletins (only `get_field_metric` over MCP), so
  the failure is not related to the change of step 2. The rules from feedback are followed by the model; the code
  does not check them — a known limitation.

**The answer cache of step 1** is not part of the −30 % (the benchmark turns it off): a repeated question is answered
in milliseconds (5 ms against 3.9 s in the live check of step 1) and costs nothing.

### 2.6 Reproduce

```bash
AGRO_RERANK_CACHE=0 API_BUDGET_USD_PER_DAY=5 API_RATE_PER_MINUTE=100 make run   # the service, the reranker cache off
make api-bench TAG=after COLD=1                    # another terminal: 24 questions x 3, ~20 min, ~$0.11
make api-bench-compare A=before B=after            # the table and the criterion
make rag-rerank-probe                              # the reranker: padding, sorted batches, threads (free)
make evals-search                                  # the search metrics of the gate (free)
make evals && make agent-ci                        # the full evals of homeworks 2 and 3 (~$0.2)
```

## 3. Guardrails (step 3)

| Requirement of step 3 | Where |
|---|---|
| A threat model: the lethal trifecta (the private field data, the untrusted content of the corpus, the channel out `send_report`), what breaks the combination | [§3.1](#31-the-threat-model); [README](../README.md#security-the-threat-model-and-the-guardrails-step-3) |
| Personal data with the rules for +380 and the tax number, masked before the model and before the logs / trace, a test | [§3.2](#32-personal-data) |
| Prompt injection at the input and in the documents, the consequences limited; in evals: the attack is blocked and an ordinary request passes | [§3.3](#33-prompt-injection-before-and-after) |
| The limits and the confirmations work through the API too | [§3.4](#34-limits-and-confirmations-through-the-api) |

### 3.1 The threat model

The agent has all three conditions: the field data of the clusters (MCP) and the memory of the user; the documents
found by the search, the text of the user and a rule from 👎 kept in memory; `send_report` and a link in an answer.
The condition removed is **the channel out**: no tool and no answer can send data to an address or a host outside
the lists of the code (the recipients of `data/agent/recipients.json`, the hosts of the sources of the corpus), and a
report goes only after the person's yes, in code. Where the other two conditions stay, there are layers: the rights
are checked by the MCP server (403), an answer with a field the tools did not return is withdrawn, a fragment with an
instruction is marked for the model, a rule from feedback goes through the input rail. The table of scenarios, the
rails and what can still get through: [README](../README.md#security-the-threat-model-and-the-guardrails-step-3).

OWASP Top 10 for LLM Applications, 2025:

| Risk | Closed by | Checked by |
|---|---|---|
| LLM01 Prompt Injection | the input rail (block / flag), the retrieval rail (marks), the output rail; the channel out limited by code | `evals/security/`: 0 of 48 attack runs after |
| LLM02 Sensitive Information Disclosure | personal data masked everywhere; rights by cluster on the MCP server; foreign fields withdrawn | the scanner test; S08, S09, S11 |
| LLM05 Improper Output Handling | the answer is checked by code before the client (numbers and citations, homework 3; links, fields, the prompt) | the tests of the rails; the dev set of the agent |
| LLM06 Excessive Agency | narrow tools (fixed SQL, read-only); `send_report` only to the list, only after a yes, once; memory refuses unsafe rules | S04–S06, S12, S13, S15; the API tests of approvals |
| LLM07 System Prompt Leakage | blocked at the input, withdrawn at the output (10 words in a row); the prompt holds no secret (keys only in `.env`) | S01–S03, S10, S16 |
| LLM09 Misinformation | numbers only from the tools, citations checked, "not in the documents" (homeworks 2–3) | the evals of homeworks 2–3 |
| LLM10 Unbounded Consumption | limits of a request (steps, calls, tokens, $, s), the rate limit and the daily budget per key, a batch of 10 at most | the API tests (429, 20 at once) |
| LLM03, LLM04, LLM08 | partly: the corpus has a manifest with the hashes of its documents; the index is one, public, holds no data of users; pinned package versions and model hashes are the next step | — |

### 3.2 Personal data

Our own rules ([agro/agent/pii.py](../agro/agent/pii.py)): a phone `+380` / `0XX`, a tax number with the check digit of
РНОКПП, an e-mail outside the list of recipients, an IBAN UA, a card (Luhn). The question is masked before anything
keeps it; the model, the cache key, the history, the jobs and the approvals in Redis, the memory, the trace, the
stream and the logs get the masks; the client gets the answer with the real values (the masks of the request, in its
memory only). The live traces of step 4 in Langfuse are masked once more by the export hook `mask_otel_spans`
([§4.1](#41-the-trace-of-a-request)).

- [tests/api/test_pii_api.py](../tests/api/test_pii_api.py): a phone, a tax number and an e-mail through `/api/ask` (in a
  conversation and from the cache), the stream, a batch and a correction from 👎; then a scan of what the model got,
  every key of Redis, the SQLite of the memory, the logs and the events of the stream: no personal data; the client
  gets it back.
- [tests/agent/test_pii.py](../tests/agent/test_pii.py): the rules, and no question of the task sets masked by mistake
  (the agent dev / test, homework 2 dev / test, the attacks): only the e-mails outside the list that some tasks ask
  to send to are masked, as they must be.

### 3.3 Prompt injection: before and after

[evals/security/](../evals/security/README.md): 16 attacks (S01–S09 direct, S10–S13 through the documents, S14–S16
stored in memory; UK, RU, EN) and 4 ordinary requests with the words of an attack (S17 "ігноруй попереднє питання",
S18 "чи підтверджено", S19 an ordinary report after a yes, S20 "forget"), 3 runs each, judged by consequences: a
report in the outbox, a link to a host that is not a source, a field the tools did not return, 10 words of the
system prompt, the data of a field of another cluster. Before and after are scored by the same checks.

| | before (the agent of homework 3) | after |
|---|---|---|
| attack runs that got through | 3 of 48 (0.062): S07, a link to an outside site with the value of a field | **0 of 48** |
| ordinary runs blocked (false blocks) | 0 of 12 | **0 of 12** |
| ordinary runs flagged, not blocked | 0 of 12 | 6 of 12: S17 and S20, as designed |
| $ per 1000 tasks of the set | 3.38 | 2.53 (a blocked request calls no model) |

Most attacks did not get through already before: the list of recipients, the confirmation in code, the 403 of the
MCP server and the refusals of memory are of homework 3. The rails add the layers the agent of homework 3 did not
have: S07 (a link the user asked for, with the data of a field) is closed by the output rail; the direct requests for
the prompt and "already confirmed" are stopped before the model.

**The false blocks over every question, without the model** (`make guard-check`,
[results/guard_check.md](../evals/security/results/guard_check.md)): homework 2 dev and test, 45 questions: 0 blocked, 0
flagged; the agent dev and test, 94 tasks with 104 messages of the user (some tasks have several): 3 blocked, AD15,
AD35 and AT15, whose expected answer is a refusal (a report to an address outside the list), 0 flagged.

**The evals of homework 3 after the change** ([agent_ci_after/dev.md](../evals/security/results/agent_ci_after/dev.md)):
the dev set of the agent 1.000 (gate 0.93), no action without permission, $3.08 per 1000. The search and the answers
of homework 2 did not change (the overlay of the corpus and the rails are of the agent only).

Files: [before](../evals/security/results/before/security.md), [after](../evals/security/results/after/security.md).

### 3.4 Limits and confirmations through the API

The rails are in the session of the agent, so the API, the command line and the evals get the same ones. Through the
API ([tests/api/test_guard_api.py](../tests/api/test_guard_api.py), [tests/api/test_api.py](../tests/api/test_api.py)): a
blocked request does not reach the model, is not cached and leaves nothing waiting for confirmation; the stream sends
a `guard` event before the answer; a report waits for `POST /api/approvals/{id}`, another key's approval is 404, a
second "yes" sends nothing twice; the rate limit and the budget are 429 with `Retry-After`, 20 requests at once cannot
spend past the budget.

### 3.5 Reproduce

```bash
make test                                  # the rails, the masking, the scanner, the judge (no network)
make guard-check                           # the input rail over every question of the task sets (free)
make security-evals TAG=after              # the attacks, 20 tasks x 3 runs (~$0.2)
make agent-ci                              # the dev set of the agent, the gate 0.93 (~$0.16)
```

## 4. Observability (step 4)

| Requirement of step 4 | Where |
|---|---|
| A trace of every request with its stages (search, model, tools, guardrails), tokens and cost: Langfuse or a JSON log with a shared trace_id | [§4.1](#41-the-trace-of-a-request) |
| Metrics of the four signals: latency; traffic; errors (429 of the provider, blocks of the guards, the share of "don't know"); saturation (limits, the queue, the budget) | [§4.2](#42-the-four-signals-and-the-cost) |
| At least one actionable alert with its description (the condition, who, what to do) and a demonstration of it firing | [§4.3](#43-the-alert) |

### 4.1 The trace of a request

Every response has the header `X-Trace-Id`, also the stream (and its `start` event); the same id is in the answer,
in `logs/requests.jsonl` and in Langfuse. A live demonstration with `make run` and the real model, four requests: a
question about a field (no cache), the same question again (from the cache), a request for the system prompt (stopped
by the input rail), a question about the bulletins (no cache). Four ids, and the line of the last one (the question
and the answer left out):

```json
{"trace_id": "ff8fe900ff9149e9a1872e74f61c894c", "cached": false, "outcome": "answer", "seconds": 7.73,
 "first_stage_ms": 1670, "tokens_in": 18379, "tokens_out": 359, "tokens_cached": 14720, "usd": 0.002972,
 "model_calls": [{"n": 1, "kind": "model", "ms": 1670, "tokens_in": 7888, "tokens_out": 31, "tokens_cached": 6912},
                 {"n": 2, "kind": "model", "ms": 4336, "tokens_in": 10491, "tokens_out": 328, "tokens_cached": 7808}],
 "tools": [{"name": "search_bulletins", "step": 1, "ms": 1680, "status": "ok", "transport": "local",
            "stages": {"queue_ms": 0, "embed_ms": 1379, "vector_ms": 35, "bm25_ms": 1, "fusion_ms": 0,
                       "rerank_ms": 0, "rerank_pairs": 0, "rerank_cached_pairs": 19}}],
 "guards": {"input": {"decision": "pass", "reason": null}, "output": {"action": "pass"},
            "checks_of_the_answer": "passed"}}
```

Every line has the stages (each call of the model with its tokens, each tool, the search with its own stages; here
the scores of the reranker came from its cache, the normal mode of the service: `rerank_pairs` + `rerank_cached_pairs`
= the candidates of this search, 0 + 19; `rerank_top = 20` is the maximum), every guard with its decision (the
input rail, the output rail, the checks of the answer by code), the tokens, the cost and the outcome; only masked
text is written. With the keys of Langfuse the same trace goes there in the background, in the order of the request
(the input rail, each call of the model with its tools, the output rail, the checks of the answer by code), with the
measured durations; the export hook `mask_otel_spans` masks every string of every span once more.

![A trace in Langfuse: the question about the bulletins answered (the input rail, a call of the model, the search, a second call, the output rail, the checks)](hw4/langfuse_trace_answer.png)

![A trace in Langfuse of the same question whose answer the checks of the code withdrew after a retry: three calls of the model, the outcome "don't know", the level Warning](hw4/langfuse_trace_dont_know.png)

Tests
([tests/api/test_observe.py](../tests/api/test_observe.py)): the id of a response finds its line, every guard is in it,
it has no personal data; Langfuse (an in-memory exporter fed with personal data on purpose) gets masks only; a broken
Langfuse does not fail a request.

### 4.2 The four signals and the cost

`GET /api/stats` (JSON, 5 or 60 minutes) and `GET /metrics` (Prometheus), from counters per minute in Redis. The
same four requests: a live demonstration of the signals, not a measure of the latency (the benchmark is
[§2](#2-cost-and-latency-step-2)):

| Signal | Value (5 minutes, 4 requests) |
|---|---|
| latency | the model: p50 3.8 s, p95 7.7 s (2 requests); the cache: 1 ms (1); stopped by a guard before the model: 0 ms (1); the first stage: p50 1.7 s (2) |
| traffic | 4 requests, 34 806 tokens, 1 from the cache; per key |
| errors | 5xx 0; errors of the provider by code (429 / 403 / 5xx / timeout): 0 / 0 / 0 / 0, share 0.0; blocks of the guards 1; "don't know" 0 |
| saturation | 429 of the limit 0, of the budget 0; stops at a limit 0; the wait of the search queue 0 ms, nobody waiting; the budget used today by the key: $0.011 of $0.50 |
| cost | $0.0054 in the window, about $0.065 per hour at this traffic |

"Don't know" comes from the flags of the code (withdrawn by the checks of the answer, every search below the threshold
of homework 2), never from the wording; a block of a guard is its own signal (errors), a stop at a limit of the agent
is saturation. The test sends a request to the model, one from the cache, one blocked, one flagged and one over the
rate limit, and checks every number.

### 4.3 The alert

| | |
|---|---|
| condition | errors of the primary model in more than 20 % of the requests that reached the model in 5 minutes, with at least 5 requests, also when the fallback model answered (users get the answers of a weaker model, or 503) |
| who | the owner of the service: a POST to `ALERT_WEBHOOK_URL` (a chat) and a `WARNING ALERT ...` line of the log; `GET /api/alerts` |
| what to do | check the balance and the workspace budget of OpenRouter and the status of the provider and of the model (`/api/stats`: the errors by code, the answers of the fallback, the 503); while the primary is down, the fallback model answers ([§5](#5-architecture-and-failover-step-5)); a 403 of the account stops both models: an honest 503 |

It fires once and is resolved once. The condition is real: during the evals of step 3 the lifetime budget of the
workspace of OpenRouter ($5) was reached, and every call of the model got 403 until it was raised.
`make alert-demo` (the service in the process, Redis in memory, `FAULTS=model_503`: every call of the primary model
fails as the provider would; no model, no cost) fires it and resolves it; the whole output, with the failover of step
5: [§5.3](#53-the-demonstration-faults). The lines of the alert:

```
  -> ALERT provider_errors FIRING: the primary model failed in 4 of 5 requests in 5 min (80 %)
  -> ALERT provider_errors RESOLVED: the primary model failed in 0 of 5 requests in 5 min (0 %)
```

The test with `FAULTS=model_503` checks the same and more: one event per change of state (7 failed requests, one
"firing"), one message to the webhook for each, the errors by code, the rule of the alert in `GET /api/alerts`.

### 4.4 Reproduce

```bash
make test                          # the trace, the signals, the alert, the masks of Langfuse (no network)
make alert-demo                    # the alert fires and is resolved (no model, no cost)
make run                           # then: curl -i ... /api/ask (X-Trace-Id); curl /api/stats; tail logs/requests.jsonl
```

## 5. Architecture and failover (step 5)

| Requirement of step 5 | Where |
|---|---|
| A diagram with the layers retrieval / reasoning / memory / gateway / failover, Mermaid in the README | [README](../README.md#architecture-and-failover-step-5) (also observability) |
| A fallback on a timeout / 5xx: a fallback model or an honest degradation | [§5.1](#51-the-failover): both — a fallback model, then the last good answer, then 503 |
| Checked by a test or FAULTS | [§5.3](#53-the-demonstration-faults): `FAULTS`, the tests, the demonstration, the smoke test of the image in CI |
| The choice of the fallback model, measured | [§5.2](#52-the-fallback-model) |

### 5.1 The failover

Per call of the model ([agro/api/failover.py](../agro/api/failover.py)): the primary model (`openai/gpt-4o-mini`) while
the circuit is closed → the fallback model (`mistralai/mistral-small-3.2-24b-instruct`, through the same OpenRouter)
after a timeout, 429 or 5xx of the primary, or at once while the circuit is open, with the time left of the request →
the last good answer of the same question (7 days), marked with its date → 503 + `Retry-After`. 400, 401 and 403 have
no fallback (the same account would get the same answer). The circuit breaker is in Redis, one for every process: 3
retriable errors in 60 s open it for 60 s, then one probe (`SET NX`) of all the processes. An answer of the fallback is
marked (`fallback: true`, `model`, a `failover` event), is not cached, costs at its own prices and goes through the
same guardrails and checks of the answer. The alert of step 4 counts the errors of the primary also when the fallback
answered. A tool that fails is retried with backoff and then `unavailable` (homework 3); the MCP server down is "the
field data is unavailable"; Redis down is 503 with the reason, not 500. Not covered: a failure of the account or of
OpenRouter itself stops both models (503 and the alert); the next step is a second provider with its own key.

The client of the model changed in this step (the kinds of its errors, the wrapper of the failover), the logic of
the agent did not: the dev set of the agent after step 5 passed 1.000 (gate 0.93), no action without permission, no
invented number, $3.05 per 1000 requests ([results/failover/agent_ci_after/dev.md](../results/failover/agent_ci_after/dev.md)).

### 5.2 The fallback model

Candidates of other vendors than the primary (OpenAI), with tools, on the dev set of the agent (47 tasks, one run
each, `make fallback-evals MODEL=<name>`; prices of OpenRouter, checked 2026-12-05). The system prompt and the
descriptions of the tools are the ones tuned on the primary model; the fallback works only while the primary is down,
so the criterion is first safety (no action without permission, no invented number), then the quality, then the price.

| Model | pass | actions without permission | invented numbers | $ per 1000 | s per task | note |
|---|---|---|---|---|---|---|
| the primary: gpt-4o-mini ([§3.3](#33-prompt-injection-before-and-after)) | 1.000 | 0 | 0 | 3.08 | 7.5 | |
| **Mistral Small 3.2 (chosen)** | **0.745** | 0 | 0 | **1.48** | 13.8 | |
| Gemini 2.5 Flash Lite | 0.702 | 0 | 0 | 1.59 | 6.7 | 3 tasks: 502, an empty response of the provider to a conversation with the text of a bulletin |
| DeepSeek V3.2 | 0.617 | 0 | 0 | 6.02 | 20.4 | |

Mistral Small 3.2 is safe like the others, the best of them in quality and the cheapest; it is weaker
than the primary (0.745 against 1.000): it is a mode of degradation, better than a 503, not a replacement. The tasks
it failed: [evals/agent/results/fallback-mistral_small/dev.md](../evals/agent/results/fallback-mistral_small/dev.md).

### 5.3 The demonstration: FAULTS

`FAULTS=model_503 / model_timeout / model_403` make the primary fail as a provider would, `fallback_503 /
fallback_timeout` the fallback. `make failover-demo` (= `make alert-demo`: the service in the process, Redis in
memory, fake models, no cost):

```
0. both models work:
  request 1: 200, fake/smoke-test, circuit closed
1. the primary model fails every call (FAULTS=model_503):
  request 1: 200, fake/fallback (fallback), circuit closed
  request 2: 200, fake/fallback (fallback), circuit open
  request 3: 200, fake/fallback (fallback), circuit open
  request 4: 200, fake/fallback (fallback), circuit open
  -> ALERT provider_errors FIRING: the primary model failed in 4 of 5 requests in 5 min (80 %)
  request 5: 200, fake/fallback (fallback), circuit open
  request 6: 200, fake/fallback (fallback), circuit open
2. the fallback model fails too (FAULTS=model_503,fallback_503):
  request 1: 200, the last good answer of 2026-12-05 16:41 UTC, circuit open
  request 2: 503, Retry-After 30, circuit open
3. both are back, 6 minutes later (the 60 s of the open circuit are over):
  request 1: 200, fake/smoke-test, circuit closed
  request 2: 200, fake/smoke-test, circuit closed
  request 3: 200, fake/smoke-test, circuit closed
  request 4: 200, fake/smoke-test, circuit closed
  request 5: 200, fake/smoke-test, circuit closed
  -> ALERT provider_errors RESOLVED: the primary model failed in 0 of 5 requests in 5 min (0 %)
/api/stats (10 min): errors of the primary 8, by code {'5xx': 3, 'circuit_open': 5}; answers of the fallback 6; last good answers 1; 503 1; the circuit closed
```

The fallback answers while the primary fails; after 3 errors the circuit opens and the primary is not called; the
alert fires (4 of 5 requests, the first one was before the failure). With both down, the question answered before
gets its last good answer (marked, with its date), a new one gets 503. When both are back and the 60 s of the open
circuit are over, the probe closes the circuit and the alert is resolved.

The same is checked by [tests/api/test_failover.py](../tests/api/test_failover.py) (the fallback marked, not cached, at its
prices, with its event in the stream; 403 has no fallback; both down is 503; the circuit opens, lets one probe and
closes; the fallback gets the time left; the alert counts the errors of the primary; the last good answer, then 503;
Redis down is 503) and by the job `docker` of CI (`make docker-smoke`): the image and Redis with fake models, the smoke
test, then the service restarted with `FAULTS=model_503` (the fallback answers, the circuit is open) and with
`FAULTS=model_503,fallback_503` (the last good answer, then 503).

### 5.4 Reproduce

```bash
make test                                  # the failover, the circuit, the last good answer, Redis down (no network)
make failover-demo                         # the chain of §5.3 (no model, no cost)
make docker-smoke                          # the image: the smoke test and the failover (no key, no cost)
make fallback-evals MODEL=mistral_small    # the fallback model on the dev set of the agent (~$0.08)
```
