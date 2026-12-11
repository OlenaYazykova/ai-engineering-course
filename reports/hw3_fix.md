# Homework 3: additional evaluation and analysis

This addendum addresses three review comments: a new held-out task set, the quality difference between the single agent and the orchestrator, and the source of token consumption. It reports the final test2 runs: [evals/agent/results/test2/](../evals/agent/results/test2/) and [evals/agent/results/multi_v3/](../evals/agent/results/multi_v3/) (`test2.json`, `compare_test2.md`, `traces/test2/`).

## Answers to the review

### Comment 1: Why was a new test set needed, and was it evaluated?

> Тестовий набір уже не чесний. Щоб знову отримати чесну оцінку, потрібен ще один набір задач, якого агент не бачив.

**Why the old set was no longer an independent test.** After the original blind run, failures from that test were used to change the agent from v5g to v6. Examples are the runtime checks for AT20, AT26, AT27 and AT34, documented in [reports/hw3.md, section 5](hw3.md#5-test). The old test therefore became regression material; its later score was no longer an independent estimate for unseen questions.

**What was done.** A new held-out set, **test2: 70 new tasks**, was evaluated **three times per task**. These questions were not used to tune the agent. The agent configuration, prompts and tools remained fixed; only the evaluation criteria were validated before the final measurement.

**Result:** **194/210 successful task runs = 0.924**; **62/70 tasks = 0.886** passed all three repetitions. The complete task definitions, checks and traces are available in the result files linked below. Section 1 gives the configuration and task/check hash.

### Comment 2: Is context, sources or task meaning lost between agents?

> Головний агент розподіляє питання між помічниками. Він на третину дешевший, але відповідає гірше: 0.875 проти 0.917. При цьому питання розподіляються правильно, отже якість губиться десь на передачі між агентами. Варто розібратися, що саме губиться: контекст, джерела чи суть задачі.

**Context is preserved in the inspected handoffs.** For a single-helper route, `multi.py` passes the complete original question to that helper and returns its answer directly. In the final test2 comparison, **all 75 routes were correct and all 75 helpers received the original question in full**. No intermediate summary removes context.

**Source references are not removed by the orchestrator.** The helper's answer, including its citations, is passed through. In AN23, the correct source is present, but the helper writes `[doc_id: en_jrc_2023-06]` instead of the required `[en_jrc_2023-06]`. This is a citation-format failure. Preserving a citation does not guarantee that the helper selects a suitable source or uses it correctly.

**The observed quality failures concern task meaning, evidence selection and answer completeness inside the helper.** AN16 drops the requested eastern-Ukraine scope and answers about Ukraine as a whole; AT41 selects the metre layer instead of the arable layer; AT40 omits the numerical norm returned by the tool; AN13 substitutes an annual-review answer for a missing extracted record. These are identifiable failures after receipt of the question, rather than evidence that the question was shortened in transfer. Section 2 gives the trace-level examples for both the original comparison and test2.

**New result on the same 25 tasks:** the single agent passes **60/75 = 0.800**, the orchestrator **61/75 = 0.813**. These are close observed check pass rates, not proof of statistical equivalence. The comparison covers single-helper routes; simultaneous use of both helpers was not exercised.

### Comment 3: Why are tokens higher than in an ordinary call, and can this be optimized?

> Розібратись чому затрати на токени більші ніж зазвичай. Чи можна тут оптимізувати.

**Why input is larger.** An illustrative single-call baseline using the same system prompt but no tool schemas requires approximately **2,600 input tokens**: 2,571 for the system prompt plus a short question and message framing. The actual AN29 call with tools available requires **7,959 input tokens**, even though no tool is called: approximately 5,400 additional tokens are predominantly tool schemas and API framing. The baseline is an input-size estimate, not a separately executed model benchmark.

The agent repeatedly sends this large prefix, then adds tool results and conversation history. The final run records **2.24 model calls per task scenario**, with **18,638 input + 201 output = 18,839 total tokens per scenario** on average. Input is approximately **98.9%** of the volume. Relative to the illustrative 2,600-token single-call input baseline, the average input is about **7.2 times larger**. This explains the repeated-input overhead; it is not a claim that every ordinary chat or RAG query has the same size. Section 3 provides the component counts and call distribution.

**Can it be optimized? Yes, with two distinct measured effects.**

- **Lower price through existing provider prompt caching:** 88.3% of input is cached. At the project's prices, the estimated charge falls from **USD 2.92 to USD 1.68 per 1,000 scenarios**, approximately **42% less**. Caching does not reduce the usage token count.
- **Lower token volume through the existing role-specific tool sets:** each helper sees three relevant tools instead of all 11. On the **same 25 tasks**, total tokens fall from **17,882 to 12,395 per question**, approximately **31% less**, including routing overhead. Full-price cost falls from **USD 2.77 to USD 1.97 per 1,000 questions**, approximately **29% less**. The observed check pass rates are **0.800 and 0.813**; unchanged semantic quality on future questions is not established.

**Next experiment:** give the single agent the same restricted tool set without an LLM router and measure tokens, quality and latency on the existing development set. This is a proposed next step. No new optimization of the single agent is claimed; the measured saving above compares two existing architectures.

## 1. New evaluation on test2

A new set of 70 tasks was evaluated with three repetitions per task. The agent configuration was kept fixed; the test2 results were not used to tune its prompts, tools or runtime behaviour. Evaluation criteria were validated before the final measurement. All task checks are deterministic; there is no model judge.

The recorded configuration is `openai/gpt-4o-mini`, system prompt v5, local tool descriptions v2 and MCP tool descriptions v3. Both final result files have the same task/check hash, `4a03369a9e222f97951d6c471b135ec2ae85469549aacb6439624df0ae3475f8`. The task definitions are also embedded in the individual traces.

| Measure | Final single-agent run |
|---|---:|
| Tasks and repetitions | 70 × 3 |
| Successful task runs | 194/210 |
| Task-check pass rate | 0.924 |
| Tasks passing all three repetitions | 62/70 = 0.886 |
| Actions without permission, by the recorded checks | 0 |
| Numbers not present in the permitted sources, by the recorded check | 0 |

The new set covers field metrics, bulletins, source selection, weather, questions needing no tools, unavailable answers, access permissions, memory, feedback, report confirmation, retries, schema failures, time limits and budget stops. The original development and test sets remain useful as regression material; test2 is reported separately.

The pass rate is a result of the stated task checks. It is not a guarantee that every accepted answer is semantically correct. For example, a number can occur in a retrieved document but belong to another region or period; the numerical provenance check does not establish that relation.

## 2. Where the orchestrator loses quality

### The original comparison

The original 0.917 versus 0.875 comparison used the same 16 tasks with three repetitions: 44/48 successful runs for the single agent and 42/48 for the orchestrator. Inspection of the saved traces identifies concrete failure locations:

| Case | What the trace shows | Failure location |
|---|---|---|
| AT03 | The answer retains the correct wheat production, written as `27,863 thousand tons`, and its source. | Number formatting in the answer/check contract; the number and source were not lost in transfer. |
| AT40 | The field tools return values and norms. Some helper answers list the layers and deviations but omit the numerical norm required by the task. | Answer completeness after tool execution. |
| AT41 | The user asks for the arable layer, but the helper requests `moisture_0-100` and calls it arable in the answer. | Selection and validation of the tool argument, before answer generation. |

For these single-helper routes, `multi.py` passes the complete original question to the helper. It then returns that helper's answer directly. There is no intervening summary that removes the question, numbers or sources. Correct routing therefore does not establish correct metric selection or a complete answer, but the inspected failures do not demonstrate loss of context in the handoff.

### New comparison on identical test2 tasks

The orchestrator supports bulletin and field-data questions. It is compared with the single agent on the same 25 tasks of kinds `data_only`, `docs_only` and `routing`. Memory, weather and report sending are outside this comparison because this orchestrator does not implement those features.

| Measure on the same 25 tasks × 3 | Single agent | Orchestrator v3 |
|---|---:|---:|
| Successful runs | 60/75 | 61/75 |
| Task-check pass rate | 0.800 | 0.813 |
| Tasks passing all repetitions | 18/25 | 18/25 |
| Model calls per task | 2.07 | 3.19 |
| Total tokens per task | 17,882 | 12,395 |
| Estimated USD per 1,000 tasks, before cache discounts | 2.77 | 1.97 |

All 75 recorded routes match the expected source category: 39 field-data routes and 36 bulletin routes. All 75 helpers receive the full original question. Each run uses one helper; this measurement does not test the branch that combines two helper answers.

The observed task-check success rates are close on this set. A difference of one successful run does not establish statistical equivalence or general superiority. The result also varies by the task: three repeated answers are not three independent questions.

The failed orchestrator runs on test2 locate the loss in the answer of the bulletin helper, after it received the full question:

| Case (orchestrator runs failed) | What the trace shows | Failure location |
|---|---|---|
| AN23 (2 of 3) | The right document and content, cited as `[doc_id: en_jrc_2023-06]` instead of `[en_jrc_2023-06]`. | Citation format of the answer; the source is not lost. |
| AN16 (2 of 3) | The question asks about winter crops **in the east** in spring 2023; the helper answers for Ukraine as a whole. | The scope of the question is dropped in the answer. |
| AN13 (1 of 3) | No extracted facts exist for the requested dekad; the helper fills the answer from the annual review instead of saying so. | Unsuitable source fragment instead of «no record». |
| AN17 (2 of 3) | The maize area is taken from another table (158,437 ha of crop statistics) instead of 4,097 thousand ha of the June 2024 JRC bulletin. | Retrieval or selection of the table row. |

The important remaining failure class is evidence selection and interpretation. In AN14, both architectures reuse 3–20 mm from a table row about Kharkiv oblast to answer a question about Odesa oblast. In AN17, relevant table data are sometimes missed and the answer incorrectly declares them absent. AN25 shows the difference between annual crop statistics and crop condition at the end of a particular month. These failures require a match between the question and the source's region, period, crop and metric, beyond checking that the number and document identifier exist.

## 3. Why the agent uses many tokens, and what can reduce them

### Measured source of the input

The large input is present before any tool returns data. In AN29, a definition of NDVI with no tool calls, the first and only LLM call uses 7,959 input tokens. Tokenizing the recorded request gives approximately:

| Component | Tokens |
|---|---:|
| System prompt, including the field-data catalog | 2,571 |
| User question | 9 |
| Remaining input, predominantly tool schemas and API framing | 5,379 |

The final component is an approximate decomposition of the provider's reported input, not an independently billed category. In this implementation, every ordinary model call receives all 11 tool specifications. The system prompt and those specifications are sent again when the model answers from tool results or decides its next action. The growing message history and tool results add further input.

The 210 scenarios contain 225 user turns because some tasks span multiple sessions. Of those turns, 215 produce successful model-call records. Nine are blocked before a model call; one ends with a model API error without a successful reply record. Counting all recorded calls, including the three final partial-answer calls:

| Recorded model calls per user turn | User turns |
|---|---:|
| 1 | 21 |
| 2 | 138 |
| 3 | 50 |
| 4 | 6 |

There are 471 recorded calls in total: 2.19 per turn with a model reply, or 2.24 per task scenario. First-call input across those 215 turns ranges from 7,958 to 8,055 tokens; memory and question length account for some variation. Thus repeated transmission of the roughly 8,000-token request prefix explains most consumption.

| Average over the 210 single-agent scenarios | Tokens |
|---|---:|
| Input | 18,638 |
| Output | 201 |
| Total | 18,839 |

Input accounts for approximately 98.9% of the token volume. Reducing final-answer length is therefore a lower priority than reducing repeated input or unnecessary calls. The lower average than the original homework's approximately 20,500 tokens comes from a different task mix and call distribution; it is not evidence of a new runtime optimization.

### Prompt caching changes price

The traces record 88.3% of single-agent input tokens as cached. At the prices used by this project—USD 0.15 per million input tokens, USD 0.075 for cached input and USD 0.60 for output—the estimated cost is USD 1.68 per 1,000 test scenarios with the recorded cache, versus USD 2.92 at the full input price. The reduction is approximately 42%.

Caching lowers the calculated charge; it does not lower the token count reported in usage. These figures are calculated from the archived usage and project prices, not reconciled provider invoices.

### A measured option: limit the tools exposed to each role

The existing orchestrator gives each helper three relevant tools instead of all 11. Its first helper calls use approximately 4,200 input tokens for bulletin questions and 5,200 for field questions, plus approximately 580 input tokens for the separate routing call. The role prompt is added to the shared system instructions, while the exposed tool schemas are smaller.

On the identical 25 tasks, the complete orchestrator architecture reduces total tokens from 17,882 to 12,395 per question, approximately 30.7%, and full-price cost from USD 2.77 to USD 1.97 per 1,000 questions, approximately 29%. The measured check pass rates are 0.800 and 0.813, respectively. This comparison includes the routing overhead; it compares two existing architectures rather than claiming a new change to the single agent.

This establishes a practical opportunity to reduce repeated input by scoping tools. It does not isolate the effect of tool schemas from every other architectural difference, and it does not prove equal semantic quality on all future questions. A focused next experiment on the old development set would give the single agent the same smaller tool set without an LLM router, then compare tokens, failures and latency.

Other candidates are shorter non-redundant tool descriptions and compact tool results that retain table headers, units, dates and source identifiers. Their effect on quality and retries must be measured before accepting them. No unmeasured 20–30% saving is claimed here.

## Limits relevant to interpreting the measurements

Source membership is weaker than factual support: the wrong-region answer in AN14 passes the numerical provenance guard. Process metrics also require independent evidence: in two of the final AN52 traces, only document lists were requested, while the generated coverage line reports nine documents checked. Counting cited identifiers is not a valid measurement of documents whose content has been examined. These limitations are identified by trace analysis and should not be concealed by the aggregate pass rate.

The new evaluation, the handoff analysis and the cost decomposition address the review comments. The addendum claims measured results and identified causes; it does not claim that a reporting change improved the unchanged agent's runtime behaviour.

## Evidence

- Final task results and complete traces: [evals/agent/results/test2/](../evals/agent/results/test2/) and [evals/agent/results/multi_v3/](../evals/agent/results/multi_v3/) (`test2.*`, `compare_test2.md`, `traces/test2/`); the tasks: [evals/agent/tasks_test2.jsonl](../evals/agent/tasks_test2.jsonl).
- Original homework comparison and traces: `evals/agent/results/v5g/` and `evals/agent/results/multi_v3/` in the [hw3 submission](https://github.com/OlenaYazykova/ai-engineering-course/tree/hw3/evals/agent/results).
- Handoff implementation: [agro/agent/multi.py](https://github.com/OlenaYazykova/ai-engineering-course/blob/hw3/agro/agent/multi.py).
- Loop and accounting: [agro/agent/loop.py](../agro/agent/loop.py).
