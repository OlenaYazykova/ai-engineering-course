| | before | after | change |
|---|---|---|---|
| requests with a search: end-to-end p50, s | 42.29 | 28.26 | -33 % |
| requests with a search: end-to-end p95, s | 50.02 | 40.32 | -19 % |
| all requests: end-to-end p50, s | 4.46 | 3.76 | -16 % |
| all requests: end-to-end p95, s | 47.85 | 37.33 | -22 % |
| all requests: end-to-end p99, s | 50.09 | 40.48 | -19 % |
| TTFT (checked answer) p50, s | 4.46 | 3.76 | -16 % |
| the first stage p50, s | 1.42 | 1.24 | -12 % |
| $ per 1000 (prompt cache) | 1.47 | 1.49 | +1 % |
| input tokens per request | 16658.06 | 16869.30 | +1 % |

The criterion (requests with a search: p50 −30 % or more; all requests: p95 and p99 not worse, p50 not worse within 10 %; $ per 1000 not higher within 2 %): **met**. The evals of homeworks 2 and 3 are the other half of the decision.
