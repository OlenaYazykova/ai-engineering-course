PY ?= python

# Every stage of the course project has its own prefix: extract- (homework 1), rag- (homework 2), agent- (homework 3),
# api- (homework 4). `make run` starts the service (homework 4) without Docker; `docker compose up --build` with it.

.PHONY: install test fetch run api-smoke alert-demo failover-demo api-bench api-bench-compare docker-smoke rag-run agent-db mcp-server agent-ask agent-chat agent-lint agent-evals fallback-evals security-evals guard-check agent-rescore agent-ci agent-langfuse agent-multi agent-multi-evals rag-ingest rag-chunk rag-index rag-retrieval-eval rag-rerank-probe rag-lint-testset rag-ocr-compare map-fields \
        rag-ask rag-threshold rag-answer-eval evals-label-dump evals-label-load evals-calibrate evals-search evals-run evals-baseline evals-gate evals report-charts report-charts-hw3 report-charts-course \
        extract-run extract-run-all extract-metrics extract-smoke extract-regress extract-revalidate \
        extract-before-checks extract-check-golden extract-texts

# ---------- common ----------

install:                ## install dependencies (OCR of scanned pages: requirements-ocr.txt)
	$(PY) -m pip install --no-cache-dir -r requirements.txt

test: agent-db          ## unit tests of every stage, no network
	$(PY) -m pytest -q

fetch:                  ## download the source documents (PDF / HTML) into data/raw/
	$(PY) -m agro.corpus.fetch

run: agent-db             ## the service without Docker: Redis (in Docker; or a local redis-server and REDIS_URL in .env), the API on http://127.0.0.1:8000 (docs: /docs)
	@if command -v docker >/dev/null 2>&1; then docker compose up -d --wait redis; else echo "no docker: Redis must be at REDIS_URL of .env"; fi
	$(PY) -m uvicorn agro.api.main:app --host 127.0.0.1 --port 8000

api-smoke:               ## the smoke test of a running service (the fake model of CI, or a real one): make api-smoke URL=http://127.0.0.1:8000 KEY=...
	$(PY) -m agro.api.smoke --url $(or $(URL),http://127.0.0.1:8000) --key $(or $(KEY),smoke-key-1)

alert-demo failover-demo:   ## the failover of the model and the alert: the fallback, the circuit, 503, in-process, no cost
	$(PY) -m agro.api.alert_demo

api-bench:               ## the benchmark of a running service (start it with AGRO_RERANK_CACHE=0): make api-bench TAG=before COLD=1 RUNS=3 (~25 min, ~$0.25)
	$(PY) -m agro.api.bench --tag $(or $(TAG),bench) --runs $(or $(RUNS),3) $(if $(COLD),--cold,)

api-bench-compare:       ## two benchmarks side by side and the criterion of step 2: make api-bench-compare A=before B=after
	$(PY) -m agro.api.bench --report $(A) && $(PY) -m agro.api.bench --report $(B) && $(PY) -m agro.api.bench --compare $(A),$(B)

SMOKE = docker compose -p agro-smoke -f compose.yaml -f compose.smoke.yaml

docker-smoke:            ## what CI runs: the image and Redis with the fake models (no key, no cost), the smoke test, the failover (primary down, both down), then down
	$(SMOKE) up -d --build --wait || { $(SMOKE) logs api | tail -80; $(SMOKE) down; exit 1; }
	$(PY) -m agro.api.smoke || { $(SMOKE) logs api | tail -80; $(SMOKE) down; exit 1; }
	SMOKE_FAULTS=model_503 $(SMOKE) up -d --wait --force-recreate api || { $(SMOKE) logs api | tail -80; $(SMOKE) down; exit 1; }
	$(PY) -m agro.api.smoke --phase fallback --key smoke-key-2 || { $(SMOKE) logs api | tail -80; $(SMOKE) down; exit 1; }
	SMOKE_FAULTS=model_503,fallback_503 $(SMOKE) up -d --wait --force-recreate api || { $(SMOKE) logs api | tail -80; $(SMOKE) down; exit 1; }
	$(PY) -m agro.api.smoke --phase stale --key smoke-key-2 || { $(SMOKE) logs api | tail -80; $(SMOKE) down; exit 1; }
	$(SMOKE) down

rag-run: rag-ingest rag-chunk rag-lint-testset rag-index rag-retrieval-eval rag-threshold rag-answer-eval evals  ## homework 2: RAG + evals

# ---------- stage 3: the agent (homework 3) ----------

AGENT_DB = .cache/agent/agro_data.sqlite

agent-db: $(AGENT_DB)   ## the database of the MCP server from data/agent/*.parquet and the facts of homework 1

$(AGENT_DB): data/agent/fields.parquet data/agent/fields_daily.parquet data/agent/fields_ndvi.parquet results/extract/gpt4o_mini__v2__t0.jsonl
	$(PY) main.py agent db

mcp-server: agent-db    ## the MCP server alone over stdio (the agent starts it itself): make mcp-server AGENT_USER=analyst
	AGRO_USER=$(or $(AGENT_USER),analyst) AGRO_MCP_TOOLS=$(or $(MCP_TOOLS),v3) $(PY) -m agro.mcp_server.server

agent-ask: agent-db     ## one question to the agent: make agent-ask Q="..." [AGENT_USER=analyst] [FAULTS=503:search_bulletins]
	$(PY) main.py agent ask "$(Q)" --user $(or $(AGENT_USER),analyst)

agent-chat: agent-db    ## a conversation: /down, /fix, /new, /memory, /forget [AGENT_USER=analyst]
	$(PY) main.py agent chat --user $(or $(AGENT_USER),analyst)

agent-lint:             ## the task set and the tool descriptions (no model calls)
	$(PY) main.py agent lint

agent-evals: agent-db   ## the task set: make agent-evals SPLIT=dev REPEATS=1 [ONLY=AD05,fault] [TAG=name]
	$(PY) main.py agent evals --split $(or $(SPLIT),dev) --repeats $(or $(REPEATS),1) --only "$(ONLY)" --tag "$(TAG)"

fallback-evals: agent-db   ## the dev set of the agent on a candidate fallback model, once: make fallback-evals MODEL=deepseek_v32 (~$0.1-0.2)
	AGRO_AGENT_MODEL=$(or $(MODEL),mistral_small) $(PY) main.py agent evals --split dev --repeats 1 --tag fallback-$(or $(MODEL),mistral_small)

security-evals: agent-db   ## the attacks and the benign requests near them (evals/security/), x3 (~$0.2): make security-evals TAG=before
	$(PY) main.py agent evals --split security --repeats $(or $(REPEATS),3) --tag "$(TAG)"

guard-check:            ## what the input rail blocks and flags over every question of the task sets, no model (free)
	$(PY) main.py agent guard-check

agent-ci: agent-db        ## what CI runs for the agent: the index (e5) from the chunks in git, the dev set once, the gate
	$(PY) main.py rag index --models e5
	$(PY) main.py agent evals --split dev --repeats 1 --tag ci --min-pass $(or $(MIN_PASS),0.93)

agent-rescore:             ## a saved run scored again in place by the current checks, no model calls: make agent-rescore TAG=v2 [SPLIT=dev]
	$(PY) main.py agent rescore --tag $(TAG) --split $(or $(SPLIT),dev)

agent-langfuse:            ## a saved run -> Langfuse (keys in .env), no model calls: make agent-langfuse TAG=v6 [SPLIT=dev]
	$(PY) main.py agent langfuse --tag $(TAG) $(if $(SPLIT),--split $(SPLIT))

agent-multi: agent-db      ## one question through the orchestrator and the agents of documents and field data: make agent-multi Q="..." [VERSION=v1|v2]
	$(PY) -m agro.agent.multi ask "$(Q)" --version $(or $(VERSION),v3) $(if $(AGENT_USER),--user $(AGENT_USER))

agent-multi-evals: agent-db   ## tasks docs_only, data_only, routing x3 through the orchestrator, the same checks (~$0.1): [VERSION=v1|v2] [SPLIT=test COMPARE=v5g,v6]
	$(PY) -m agro.agent.multi evals --version $(or $(VERSION),v3) --split $(or $(SPLIT),dev) --compare $(or $(COMPARE),v6)

# ---------- stage 2: RAG + evals (homework 2) ----------

rag-ingest:             ## data/raw/ -> cleaned documents in data/corpus/ + manifest (cached, OCR where set)
	$(PY) main.py rag ingest

map-fields:              ## the contours of the map of the interface from open data downloaded by hand (requirements-map.txt): make map-fields NASA=<ZIPs of NASA Harvest> ADMIN=<ua_admin> -> data/map/
	$(PY) -m agro.map.build_fields --fields data/agent/fields.parquet --zips $(NASA) --admin $(ADMIN)

rag-ocr-compare:        ## vision OCR transcripts (data/ocr/) vs EasyOCR on the same pages -> results/rag/ocr_compare.md
	$(PY) main.py rag ocr-compare

rag-chunk:              ## data/corpus/ -> data/rag/chunks.jsonl + fixed-size baseline + results/rag/chunking.md
	$(PY) main.py rag chunk

rag-index:              ## embeddings (3 models, cached) + Qdrant indexes in .cache/qdrant/
	$(PY) main.py rag index

rag-lint-testset:       ## check the test set: fields, kinds, every evidence phrase is in its document
	$(PY) main.py rag lint-testset

rag-retrieval-eval:     ## recall@k / MRR of vector / BM25 / hybrid / reranker / filters on the dev questions
	$(PY) main.py rag retrieval-eval

rag-ask:                ## one answer with sources: make rag-ask Q="Яку максимальну температуру ..."
	$(PY) main.py rag ask "$(Q)"

rag-threshold:          ## threshold of "not in the documents" from the reranker scores of the dev questions (no model calls)
	$(PY) main.py rag threshold

rag-answer-eval:        ## answers of the dev questions for k = 3 / 5 / 10 -> results/rag/answers_dev_<prompt>.md (+ .jsonl)
	$(PY) main.py rag answer-eval

evals-label-dump:       ## answers to label by hand (calibration of the judge) -> evals/calibration/to_label.xlsx
	$(PY) main.py evals label-dump

evals-label-load:       ## the filled table -> evals/calibration/labels.jsonl
	$(PY) main.py evals label-load

evals-calibrate:        ## the judge on the labelled answers vs the labels -> evals/calibration/agreement.md
	$(PY) main.py evals calibrate

evals-run:              ## the evals of the dev set: code + judge -> evals/results/dev.md (SPLIT=all REPEATS=3 for more)
	$(PY) main.py evals run --split $(or $(SPLIT),dev) --repeats $(or $(REPEATS),1)

rag-rerank-probe:       ## the reranker with the same scores but faster? padding and threads, measured on the questions of the evals (free) -> results/bench/rerank_probe.md
	$(PY) -m agro.rag.rerank_probe

evals-search:           ## only the search metrics of the gate (recall@5, hit@5, MRR) on dev and test: no model, no cost, nothing written
	$(PY) main.py evals search --split $(or $(SPLIT),all)

evals-baseline:         ## evals/results/{dev,test}.json of the final run -> evals/baseline.json
	$(PY) main.py evals baseline

evals-gate:             ## evals/results/{dev,test}.json against evals/baseline.json; fails below a threshold
	$(PY) main.py evals gate

report-charts:          ## the charts of reports/hw2.md from the result files in git -> reports/hw2/*.png
	$(PY) reports/charts_hw2.py

report-charts-hw3:      ## the charts of reports/hw3.md and README.md (homework 3) from the result files in git -> reports/hw3/*.png
	$(PY) reports/charts_hw3.py

report-charts-course:   ## the charts of REPORT.md (the course project) from the result files in git -> reports/course/*.png
	$(PY) reports/charts_course.py

evals:                  ## what CI runs, from the chunks in git: index (e5) + every question of dev and test + gate
	$(PY) main.py rag index --models e5
	$(PY) main.py evals run --split all --repeats $(or $(REPEATS),1) --fresh
	$(PY) main.py evals gate

# ---------- stage 1: structured extraction (homework 1) ----------

extract-run:            ## every experiment from config.toml (skips finished ones), then metrics
	$(PY) main.py extract all

extract-run-all:        ## redo every experiment from scratch
	$(PY) main.py extract all --force

extract-metrics:        ## metrics tables from results/extract/
	$(PY) main.py extract metrics

extract-smoke:          ## one text through one model: make extract-smoke MODEL=qwen3b ID=uk_hydromet_2023-07-d1__moisture
	$(PY) main.py extract smoke --model $(MODEL) --id $(ID)

extract-regress:        ## new prompt vs baseline on the dev golden set: make extract-regress MODEL=gpt4o_mini PROMPT=v3 BASELINE=v2
	$(PY) main.py extract regress --model $(MODEL) --prompt $(PROMPT) --baseline $(BASELINE)

extract-revalidate:     ## re-check saved answers with the current checks, then metrics (no model calls)
	$(PY) main.py extract revalidate
	$(PY) main.py extract metrics

extract-before-checks:  ## accuracy of the answers before the fact checks (git tag hw1-initial), dev and test
	$(PY) -m agro.extract.before_checks

extract-check-golden:   ## validate the dev and test golden sets
	$(PY) main.py extract check-golden

extract-texts:          ## cut data/raw/text/ into data/extract/texts/ (only the documents in data/extract/doc_ids.txt)
	$(PY) -m agro.extract.build_texts
