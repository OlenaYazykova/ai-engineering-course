"""Stage 4 (homework 4): the agent of stage 3 behind an API.

    uvicorn agro.api.main:app            # make run; docker compose up --build
    python -m agro.api.smoke             # the smoke test of a running service (CI: make docker-smoke)

Modules:
    config.py    config.toml [api] and the environment (API_KEYS, REDIS_URL, USE_FAKEREDIS, AGRO_FAKE_LLM)
    schemas.py   the input and the output (Pydantic): a wrong request is 422
    store.py     Redis: the rate limit, the budget, the cache, the conversations, the jobs, the confirmations
    service.py   one question: the conversation, the cache, the agent, a side effect waiting for a person
    deps.py      the dependencies of the endpoints (the tests replace them: dependency_overrides)
    main.py      the app: lifespan, the endpoints, the stream (SSE), the batch jobs
    fake.py      the fake model of the smoke test of CI
    smoke.py     the smoke test of a running service
"""
