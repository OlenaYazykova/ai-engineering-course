# The reranker: padding and threads (homework 4, step 2)

Reranker BAAI/bge-reranker-v2-m3 (ONNX, CPU, fastembed); 41 questions of the evals of homework 2 (dev + test) with candidates (4 without: a filter left none), up to 20 candidates each. CPU: 12 logical, 10 physical cores; fastembed creates the session without a number of threads (onnxruntime decides).

## Tokens of the pairs (real: the attention mask)

| | tokens computed | of them padding |
|---|---|---|
| real | 334062 | |
| one batch of 20 (now) | 446340 | 25% |
| sorted, batches of 2 | 352268 | 5% |
| sorted, batches of 4 | 373232 | 10% |
| sorted, batches of 8 | 393624 | 15% |

A pair: median 385 real tokens, shortest 72, longest 695.

## Sorted batches against one batch: 5 questions with the longest pairs

| question | one batch, s | by 2, s | by 4, s | by 8, s | scores |
|---|---|---|---|---|---|
| Який остаточний прогноз JRC валового збору кукурудзи в Украї | 45.6 | 38.5 | 41.9 | 42.4 | top 5 same, largest difference 0e+00 |
| What grain maize and sunflower yields did JRC forecast for U | 45.3 | 33.8 | 36.6 | 39.5 | top 5 same, largest difference 0e+00 |
| Яка урожайність кукурудзи в Одеській області по господарства | 44.5 | 31.5 | 34.4 | 37.3 | top 5 same, largest difference 0e+00 |
| Скільки пшениці зібрали в Одеській області у 2024 році (облс | 13.0 | 9.0 | 11.5 | 12.9 | top 5 same, largest difference 0e+00 |
| Якою була площа соняшнику в Україні у 2025 році за прогнозом | 45.6 | 37.0 | 38.2 | 38.9 | top 5 same, largest difference 0e+00 |

Total, one batch: 194.0 s; sorted by 2: 149.9 s (-23 %); sorted by 4: 162.4 s (-16 %); sorted by 8: 171.0 s (-12 %).

## Threads of the ONNX session (the question with the longest pairs, one batch)

| threads | s | largest difference of a score | top 5 |
|---|---|---|---|
| default (onnxruntime) | 45.6 | | |
| 1 | 100.0 | 0e+00 | same |
| 2 | 63.8 | 0e+00 | same |
| 4 | 61.4 | 0e+00 | same |
| 10 | 45.8 | 0e+00 | same |
| 12 | 44.6 | 0e+00 | same |
