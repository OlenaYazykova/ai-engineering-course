# Instructions for the coding agent

The rules the coding agent (Claude) followed in this repository. The person decides; the agent proposes, writes and
checks.

## The project

Agro-analyst: extraction (homework 1, `agro/extract/`), RAG + evals (homework 2, `agro/rag/`, `evals/`), the agent with
tools, an MCP server and memory (homework 3, `agro/agent/`, `agro/mcp_server/`, `evals/agent/`), the API over the agent
(homework 4, `agro/api/`, `Dockerfile`, `compose.yaml`). How to run: [README.md](README.md). `make test` — unit tests
without model calls; `make run` — the service without Docker; `docker compose up --build` — with it.

## How we work

1. No code that was not agreed: a new approach comes as options first.
2. Simple, not primitive: what the assignment asks is done fully, nothing extra.
3. The assignment is the reference: before a commit, every requirement against the file and the task that covers it.
4. Every change comes as a patch, tested on a copy of the repository before it is applied.
5. A number in a report comes from a result file.

## Code

- Tool descriptions and prompts live in `prompts/` as versioned files with a CHANGELOG; a new version is a new file.
- Every change comes with a unit test; `make test` passes before a commit.
- Every tool validates its arguments and its result by a schema; a failure is a status and a text for the model, never a
  crash.
- Every run of the task set is saved with the trace of every task.

## Evaluation

- dev for development, test held out; the task set is frozen before the first run on test.
- A check of a task checks the meaning (a number, a fact, a tool, a side effect), not the wording.
- A check by code states a general requirement, not the answer of a task, and is unit-tested.
- What the model must not decide is decided in code: limits, confirmation of a side effect, missing arguments, access.

## Safety and data

- Keys only in `.env`; the repository has `.env.example`.
- No private data of the company: field ids and names are invented.
- Software, models and caches go to the data disk.

## Git

- Files are added to a commit by name; only final files are in git.
- A push after a finished and checked step; tags `hw1`, `hw2`, `hw3-v1`, `hw3`.
