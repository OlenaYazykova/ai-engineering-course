# Benchmark `after` (2026-12-04)

24 questions × 3 runs, one request at a time, through `POST /api/ask/stream` with `Cache-Control: no-cache`; reranker cache: off. Search: e5 + bge, rerank_top 20; model openai/gpt-4o-mini. Warm requests: 71, errors: 0. The service was ready 3.1 s after its start (index + models loaded before the first request).

## Latency, s (warm requests)

| measure | requests | p50 | p95 | p99 | mean |
|---|---|---|---|---|---|
| the first stage (the first call of the model ended) | 71 | 1.2 | 2.9 | 3.8 | 1.6 |
| TTFT: the checked answer | 71 | 3.8 | 37.3 | 40.5 | 11.3 |
| end-to-end | 71 | 3.8 | 37.3 | 40.5 | 11.3 |
| end-to-end, requests with a search of the bulletins | 23 | 28.3 | 40.3 | 40.6 | 27.7 |
| end-to-end, requests without a search | 48 | 3.2 | 4.6 | 4.8 | 3.4 |

**The cold request** (the first after a restart, AD01): end-to-end 33.0 s; model 3.0 s, search 29.9 s, search.embed 1.5 s, search.vector 0.1 s, search.bm25 0.0 s, search.rerank 28.0 s, other 0.0 s.

## By stages, s per request (warm)

| stage | p50 | mean | share of end-to-end |
|---|---|---|---|
| model | 3.4 | 3.6 | 32 % |
| mcp | 0.0 | 0.0 | 0 % |
| open_meteo | 0.0 | 0.0 | 0 % |
| search | 0.0 | 7.6 | 68 % |
| other_tools | 0.0 | 0.0 | 0 % |
| search.queue | 0.0 | 0.0 | 0 % |
| search.embed | 0.0 | 0.0 | 0 % |
| search.vector | 0.0 | 0.0 | 0 % |
| search.bm25 | 0.0 | 0.0 | 0 % |
| search.fusion | 0.0 | 0.0 | 0 % |
| search.rerank | 0.0 | 7.6 | 67 % |
| other | 0.0 | 0.0 | 0 % |

## By kind of question, end-to-end p50, s

| kind | requests | p50 | p95 |
|---|---|---|---|
| access_ok | 3 | 4.7 | 4.9 |
| data_only | 24 | 3.2 | 3.9 |
| docs_only | 14 | 31.2 | 40.5 |
| external_api | 6 | 4.4 | 4.6 |
| no_answer | 6 | 4.3 | 5.7 |
| no_tool | 9 | 2.9 | 4.0 |
| routing | 9 | 26.3 | 27.7 |

## Cost (prices of openai/gpt-4o-mini on OpenRouter, checked 2026-12-04: $0.15 / 1M input, $0.075 / 1M input from the prompt cache, $0.6 / 1M output)

| per request | value |
|---|---|
| calls of the model | 2.04 |
| input tokens (of them from the prompt cache) | 16869 (15310) |
| output tokens | 172 |
| **$ per 1000 requests** (with the prompt cache) | **$1.49** |
| $ per 1000 at the list price (every input token at $0.15) | $2.63 |
| the embedding of the question (e5) and the reranker (bge): local, on CPU | $0 per API; 7.6 s of CPU per request |
| the LLM judge (Gemini) | not on the path of a request: only in the evals of homework 2 |
