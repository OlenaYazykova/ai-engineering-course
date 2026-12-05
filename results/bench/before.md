# Benchmark `before` (2026-12-04)

24 questions × 3 runs, one request at a time, through `POST /api/ask/stream` with `Cache-Control: no-cache`; reranker cache: off. Search: e5 + bge, rerank_top 20; model openai/gpt-4o-mini. Warm requests: 71, errors: 0. The service was ready 2.9 s after its start (index + models loaded before the first request).

## Latency, s (warm requests)

| measure | requests | p50 | p95 | p99 | mean |
|---|---|---|---|---|---|
| the first stage (the first call of the model ended) | 71 | 1.4 | 3.4 | 3.9 | 1.8 |
| TTFT: the checked answer | 71 | 4.5 | 47.9 | 50.1 | 15.0 |
| end-to-end | 71 | 4.5 | 47.9 | 50.1 | 15.0 |
| end-to-end, requests with a search of the bulletins | 23 | 42.3 | 50.0 | 50.2 | 37.8 |
| end-to-end, requests without a search | 48 | 3.8 | 5.7 | 6.8 | 4.0 |

**The cold request** (the first after a restart, AD01): end-to-end 44.2 s; model 5.7 s, search 38.5 s, search.embed 1.6 s, search.vector 0.1 s, search.bm25 0.0 s, search.rerank 36.2 s, other 0.0 s.

## By stages, s per request (warm)

| stage | p50 | mean | share of end-to-end |
|---|---|---|---|
| model | 3.9 | 4.3 | 29 % |
| mcp | 0.0 | 0.0 | 0 % |
| open_meteo | 0.0 | 0.0 | 0 % |
| search | 0.0 | 10.6 | 71 % |
| other_tools | 0.0 | 0.0 | 0 % |
| search.queue | 0.0 | 0.0 | 0 % |
| search.embed | 0.0 | 0.0 | 0 % |
| search.vector | 0.0 | 0.0 | 0 % |
| search.bm25 | 0.0 | 0.0 | 0 % |
| search.fusion | 0.0 | 0.0 | 0 % |
| search.rerank | 0.0 | 10.6 | 71 % |
| other | 0.0 | 0.0 | 0 % |

## By kind of question, end-to-end p50, s

| kind | requests | p50 | p95 |
|---|---|---|---|
| access_ok | 3 | 6.1 | 7.2 |
| data_only | 24 | 3.8 | 4.7 |
| docs_only | 14 | 43.9 | 50.1 |
| external_api | 6 | 4.8 | 5.2 |
| no_answer | 6 | 4.0 | 6.8 |
| no_tool | 9 | 3.3 | 4.1 |
| routing | 9 | 36.0 | 47.2 |

## Cost (prices of openai/gpt-4o-mini on OpenRouter, checked 2026-12-04: $0.15 / 1M input, $0.075 / 1M input from the prompt cache, $0.6 / 1M output)

| per request | value |
|---|---|
| calls of the model | 2.01 |
| input tokens (of them from the prompt cache) | 16658 (15095) |
| output tokens | 170 |
| **$ per 1000 requests** (with the prompt cache) | **$1.47** |
| $ per 1000 at the list price (every input token at $0.15) | $2.60 |
| the embedding of the question (e5) and the reranker (bge): local, on CPU | $0 per API; 10.6 s of CPU per request |
| the LLM judge (Gemini) | not on the path of a request: only in the evals of homework 2 |
