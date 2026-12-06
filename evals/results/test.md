# Evals: test (22 questions, 18 with an answer, 4 without; 1 run(s))

System: openai/gpt-4o-mini, prompt rag/v3, k 5, threshold 0.3, context 3000 tokens. Judge: google/gemini-2.5-flash-lite, prompt judge/v1. Metrics: evals/METRICS.md. With several runs: the mean, and min ... max over the runs.

| metric | value | min ... max |
|---|---|---|
| pass | **0.68** | 0.68 ... 0.68 |
| judge_correct | **0.61** | 0.61 ... 0.61 |
| judge_grounded | **1.00** | 1.00 ... 1.00 |
| correct | **0.72** | 0.72 ... 0.72 |
| cited_source | **0.83** | 0.83 ... 0.83 |
| abstained_no_answer | **1.00** | 1.00 ... 1.00 |
| false_abstain | **0.17** | 0.17 ... 0.17 |
| unsupported_numbers | **0** | 0 ... 0 |
| uncited | **0.11** | 0.11 ... 0.11 |
| retried | **0.23** | 0.23 ... 0.23 |
| retracted | **0.00** | 0.00 ... 0.00 |
| recall@5 | **0.67** | 0.67 ... 0.67 |
| hit@5 | **0.67** | 0.67 ... 0.67 |
| MRR | **0.547** | 0.547 ... 0.547 |
| cost_per_1000 | **0.572** | 0.572 ... 0.572 |
| judge_cost_per_1000 | **0.266** | 0.266 ... 0.266 |

pass@1 (the share of questions that pass in one run, mean over the runs): **0.68**. Unstable questions (pass in some runs only): none.

## Per kind (pass@1)

| kind | pass@1 |
|---|---|
| cross_lingual | 0.50 |
| exact | 0.75 |
| multi_chunk | 0.50 |
| no_answer | 1.00 |
| paraphrase | 0.50 |
| similar | 0.50 |
| stale | 1.00 |
| table | 0.50 |
| yes_no | 0.50 |

## Per question

| id | kind | passed runs | outcomes |
|---|---|---|---|
| t01 | exact | 1 / 1 | answer |
| t02 | exact | 1 / 1 | answer |
| t03 | paraphrase | 0 / 1 | answer |
| t04 | paraphrase | 1 / 1 | answer |
| t05 | cross_lingual | 0 / 1 | refused_threshold |
| t06 | cross_lingual | 1 / 1 | answer |
| t07 | table | 1 / 1 | answer |
| t08 | table | 0 / 1 | answer |
| t09 | stale | 1 / 1 | answer |
| t10 | stale | 1 / 1 | answer |
| t11 | similar | 0 / 1 | refused_model |
| t12 | similar | 1 / 1 | answer |
| t13 | multi_chunk | 1 / 1 | answer |
| t14 | multi_chunk | 0 / 1 | refused_model |
| t15 | yes_no | 1 / 1 | answer |
| t16 | yes_no | 0 / 1 | answer |
| t17 | no_answer | 1 / 1 | refused_threshold |
| t18 | no_answer | 1 / 1 | refused_model |
| t19 | exact | 0 / 1 | answer |
| t20 | no_answer | 1 / 1 | refused_threshold |
| t21 | no_answer | 1 / 1 | refused_threshold |
| t22 | exact | 1 / 1 | answer |

## Failed in run 1, with the reasons of the judge

* **t03** (paraphrase): not correct: The expected answer states that the sum of effective temperatures was 75-140 °C higher than the long-term average, while the system's answer states it was 20-25 °C higher. The provided chunks do not contain the information about the difference being 75-140 °C higher than the long-term average, but they do mention that the sum of effective temperatures was generally close to or 20-25 °C higher than the norm for the period up to October 20th.
* **t05** (cross_lingual): refused_threshold (the source was not in the context)
* **t08** (table): not correct: The answer correctly identifies the forecasted soybean area for Ukraine in 2025 as 3,003 thousand ha, which matches the expected answer and is supported by chunk [1]. However, the answer omits the comparative data (+67% vs the 5-year average, +7% vs 2024) present in the expected answer.
* **t11** (similar): refused_model (the source was in the context)
* **t14** (multi_chunk): refused_model (the source was not in the context)
* **t16** (yes_no): not correct: The answer correctly states that the yield in Kharkiv region (36.9 c/ha) was lower than the average for Ukraine (46 c/ha) in 2024. However, it incorrectly starts with "Так" (Yes) instead of "Ні" (No), contradicting the expected answer and the data presented.
* **t19** (exact): not correct: The answer correctly identifies the forecasted yields for grain maize and sunflower for Ukraine in September 2026, matching the values provided in the expected answer. However, it omits the information about production and the comparison to the 5-year average, which were part of the expected answer.

Every answer of every run: evals/results/test.jsonl
