# Benchmark `after` (2026-12-04)

24 questions × 3 runs, one request at a time, through `POST /api/ask/stream` with `Cache-Control: no-cache`; reranker cache: off. Search: e5 + bge, rerank_top 10; model openai/gpt-4o-mini. Warm requests: 71, errors: 0. The service was ready 2.9 s after its start (index + models loaded before the first request).

## Latency, s (warm requests)

| measure | requests | p50 | p95 | p99 | mean |
|---|---|---|---|---|---|
| the first stage (the first call of the model ended) | 71 | 1.7 | 3.9 | 4.1 | 2.0 |
| TTFT: the checked answer | 71 | 4.8 | 24.3 | 26.5 | 9.2 |
| end-to-end | 71 | 4.8 | 24.3 | 26.5 | 9.2 |
| end-to-end, requests with a search of the bulletins | 23 | 21.5 | 25.4 | 28.1 | 19.2 |
| end-to-end, requests without a search | 48 | 4.2 | 6.6 | 7.4 | 4.4 |

**The cold request** (the first after a restart, AD01): end-to-end 25.5 s; model 7.9 s, search 17.5 s, search.embed 1.9 s, search.vector 0.0 s, search.bm25 0.0 s, search.rerank 15.2 s, other 0.0 s.

## By stages, s per request (warm)

| stage | p50 | mean | share of end-to-end |
|---|---|---|---|
| model | 4.2 | 4.6 | 49 % |
| mcp | 0.0 | 0.0 | 0 % |
| open_meteo | 0.0 | 0.0 | 0 % |
| search | 0.0 | 4.6 | 50 % |
| other_tools | 0.0 | 0.0 | 0 % |
| search.queue | 0.0 | 0.0 | 0 % |
| search.embed | 0.0 | 0.0 | 0 % |
| search.vector | 0.0 | 0.0 | 0 % |
| search.bm25 | 0.0 | 0.0 | 0 % |
| search.fusion | 0.0 | 0.0 | 0 % |
| search.rerank | 0.0 | 4.6 | 50 % |
| other | 0.0 | 0.0 | 0 % |

## By kind of question, end-to-end p50, s

| kind | requests | p50 | p95 |
|---|---|---|---|
| access_ok | 3 | 5.7 | 6.5 |
| data_only | 24 | 4.2 | 5.8 |
| docs_only | 14 | 22.3 | 26.6 |
| external_api | 6 | 5.2 | 6.4 |
| no_answer | 6 | 5.4 | 8.7 |
| no_tool | 9 | 3.9 | 4.1 |
| routing | 9 | 18.1 | 24.1 |

## Cost (prices of openai/gpt-4o-mini on OpenRouter, checked 2026-12-04: $0.15 / 1M input, $0.075 / 1M input from the prompt cache, $0.6 / 1M output)

| per request | value |
|---|---|
| calls of the model | 2.03 |
| input tokens (of them from the prompt cache) | 16739 (14857) |
| output tokens | 170 |
| **$ per 1000 requests** (with the prompt cache) | **$1.50** |
| $ per 1000 at the list price (every input token at $0.15) | $2.61 |
| the embedding of the question (e5) and the reranker (bge): local, on CPU | $0 per API; 4.6 s of CPU per request |
| the LLM judge (Gemini) | not on the path of a request: only in the evals of homework 2 |
