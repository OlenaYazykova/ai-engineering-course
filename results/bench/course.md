# Benchmark `course` (2026-12-06)

24 questions × 3 runs, one request at a time, through `POST /api/ask/stream` with `Cache-Control: no-cache`; reranker cache: off. Search: e5 + bge, rerank_top 20; model openai/gpt-4o-mini. Warm requests: 71, errors: 0. The service was ready 3.9 s after its start (index + models loaded before the first request).

## Latency, s (warm requests)

| measure | requests | p50 | p95 | p99 | mean |
|---|---|---|---|---|---|
| the first stage (the first call of the model ended) | 71 | 1.4 | 3.6 | 5.0 | 1.7 |
| TTFT: the checked answer | 71 | 3.8 | 38.9 | 41.3 | 11.9 |
| end-to-end | 71 | 3.8 | 38.9 | 41.3 | 11.9 |
| end-to-end, requests with a search of the bulletins | 23 | 28.6 | 41.1 | 41.5 | 28.9 |
| end-to-end, requests without a search | 48 | 3.5 | 5.2 | 7.8 | 3.8 |

**The cold request** (the first after a restart, AD01): end-to-end 32.4 s; model 3.8 s, search 28.5 s, search.embed 1.5 s, search.vector 0.1 s, search.bm25 0.0 s, search.rerank 26.6 s, other 0.0 s.

## By stages, s per request (warm)

| stage | p50 | mean | share of end-to-end |
|---|---|---|---|
| model | 3.6 | 3.8 | 32 % |
| mcp | 0.0 | 0.0 | 0 % |
| open_meteo | 0.0 | 0.0 | 0 % |
| search | 0.0 | 8.0 | 67 % |
| other_tools | 0.0 | 0.0 | 0 % |
| search.queue | 0.0 | 0.0 | 0 % |
| search.embed | 0.0 | 0.0 | 0 % |
| search.vector | 0.0 | 0.0 | 0 % |
| search.bm25 | 0.0 | 0.0 | 0 % |
| search.fusion | 0.0 | 0.0 | 0 % |
| search.rerank | 0.0 | 7.9 | 67 % |
| other | 0.0 | 0.0 | 0 % |

## By kind of question, end-to-end p50, s

| kind | requests | p50 | p95 |
|---|---|---|---|
| access_ok | 3 | 4.0 | 9.3 |
| data_only | 24 | 3.5 | 3.8 |
| docs_only | 14 | 33.9 | 41.3 |
| external_api | 6 | 5.1 | 5.5 |
| no_answer | 6 | 4.3 | 6.3 |
| no_tool | 9 | 3.4 | 4.2 |
| routing | 9 | 27.2 | 28.0 |

## Cost (prices of openai/gpt-4o-mini on OpenRouter, checked 2026-12-04: $0.15 / 1M input, $0.075 / 1M input from the prompt cache, $0.6 / 1M output)

| per request | value |
|---|---|
| calls of the model | 2.07 |
| input tokens (of them from the prompt cache) | 17284 (16177) |
| output tokens | 173 |
| **$ per 1000 requests** (with the prompt cache) | **$1.48** |
| $ per 1000 at the list price (every input token at $0.15) | $2.70 |
| the embedding of the question (e5) and the reranker (bge): local, on CPU | $0 per API; 8.0 s of CPU per request |
| the LLM judge (Gemini) | not on the path of a request: only in the evals of homework 2 |
