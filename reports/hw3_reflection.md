# Reflection: homework 3 with a coding agent

> Written for the git tag `hw3`, where it was `REFLECTION.md` in the root of the repository.

Most of the code was written by a coding agent (Claude) by the rules of [CLAUDE.md](../CLAUDE.md): I set the tasks and
chose the approach, the agent proposed options, wrote the code and the tests, and I reviewed every change before it
went in. Commits: step 1 `2b6c749`, step 2 `3f8da67` (tag `hw3-v1`), step 3 `f886ff7`.

## How the generated code was checked

- **Tests:** 222 unit tests without model calls (`make test`), on every limit, fault, side effect, the rights of the MCP
  server, memory, feedback and every check of the answer.
- **Review of diffs:** every change came as a patch, tested by the agent on a copy of the repository and read by me
  before it was applied.
- **Runs:** every change of the agent was measured on dev (3 runs) and compared task by task by the traces
  ([evals/agent/results/](../evals/agent/results/)).
- **Checks replayed before a run:** every new check of the answer was run over all saved answers of earlier runs (1275)
  before the agent was run with it; it fired only where an answer breaks its requirement.
- **The assignment as a checklist:** before every commit, each requirement against the file and the task that covers it.

## Episodes

### 1. Step 1 checked against the assignment

- **Asked:** the agent with tools, limits, faults and a side effect.
- **Good:** the loop with limits and a partial result, the fault wrapper, the confirmed report — working from the first
  runs.
- **Rewritten:** the step was built from the plan, not line by line from the assignment; the check against the assignment
  found three gaps, fixed in step 1 (`2b6c749`): "when not to call" in
  every tool description ([prompts/agent/tools-v1.json](../prompts/agent/tools-v1.json)), several faults for one tool as
  in `FAULTS=timeout,schema` ([agro/agent/faults.py](../agro/agent/faults.py)), and a missing recipient handled in code,
  not in the prompt ([agro/agent/executor.py](../agro/agent/executor.py)).

### 2. Adding files to a commit

- **Asked:** the commands to commit step 1.
- **Good:** commands with their expected output, one step at a time.
- **Rewritten:** `git add evals/agent/` would have added the results of local runs to the commit of step 1, and the
  results in git would not match the report; caught in review. Files are added by name since then.

### 3. A missing recipient: from the prompt to code

- **Asked:** the agent must ask whom to send a report to when the recipient is not named.
- **Good:** every version was measured on dev, so a regression on a neighbouring task was seen at once.
- **Rewritten:** a rule of the prompt fixed one case and broke another, because `gpt-4o-mini` does not keep a rule with
  two branches ("no recipient — ask; a recipient — send"); the decision was moved to code — an empty
  recipient returns `needs_input` before anything is sent ([agro/agent/executor.py](../agro/agent/executor.py),
  [prompts/agent/CHANGELOG.md](../prompts/agent/CHANGELOG.md)).

### 4. Table columns lost between chunks

- **Asked:** answers from the JRC tables (area, yield, production).
- **Good:** the cause was found in the trace: the fragment had the rows of a table without its header.
- **Rewritten:** a rule of the prompt cannot give the model a header it never saw, so the search puts the header rows
  back from the full document
  (`restore_headers`, [agro/agent/tables.py](../agro/agent/tables.py), `2b6c749`); the index of homework 2 did not change.

### 5. Checks of the answer

- **Asked:** deterministic checks so that a wrong answer does not reach the user.
- **Good:** every check was tested on its case and on the case next to it.
- **Rewritten:** the first checks each handled one cause of a failure, and a task still failed on a second cause once
  the first was fixed; they were reworked into one rule — after the one
  more try the final answer is checked again, wrong content is withdrawn, a required sentence is added by code
  ([agro/agent/loop.py](../agro/agent/loop.py), [agro/agent/guards.py](../agro/agent/guards.py), `f886ff7`).
