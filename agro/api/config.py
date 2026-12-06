"""Settings of the API: config.toml [api] (limits, TTLs) and the environment (.env: keys, Redis, the fake model).

    API_KEYS=key1:analyst,key2:agronomist_k5,key3:director   # the key decides whose data (users.json) the agent sees
    REDIS_URL=redis://localhost:6379/0
    API_RATE_PER_MINUTE=10, API_BUDGET_USD_PER_DAY=0.5      # optional: override config.toml [api] (the benchmark)
    USE_FAKEREDIS=1          # Redis in memory of the process (no Redis server): tests and a quick look
    AGRO_FAKE_LLM=1          # the model replaced by a fake: ONLY the smoke test of CI (no key, no cost, no index)

A key is never written anywhere: Redis, the logs and the trace get its id (the first 12 hex of its sha256).
"""

import hashlib
import json
import os
import tomllib
from dataclasses import dataclass, field

from ..common.settings import ROOT
from ..agent.settings import AGENT_DATA


def key_id(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class Client:
    """Who calls: the id of the API key (not the key) and the user of the agent behind it."""
    key_id: str
    user: str
    name: str
    clusters: tuple[str, ...]


@dataclass
class ApiSettings:
    rate_per_minute: int = 10
    budget_usd_per_day: float = 0.50
    cache_ttl_seconds: int = 3600
    stale_ttl_seconds: int = 7 * 86400          # the last good answer, for the degradation when no model answers
    session_ttl_seconds: int = 86400
    job_ttl_seconds: int = 86400
    batch_max: int = 10
    question_max_chars: int = 2000
    search_slots: int = 1
    monitor_users: tuple[str, ...] = ("director",)     # the tab of the monitoring: the masked questions of every user
    fallback_model: str = "mistral_small"       # config.toml [models.*]; "" = no fallback, an honest 503
    breaker_failures: int = 3                   # retriable errors of the primary model ...
    breaker_window: int = 60                    # ... in this many seconds open the circuit ...
    breaker_open_seconds: int = 60              # ... for this many seconds (then one probe)
    keys: dict[str, Client] = field(default_factory=dict)      # key -> Client
    redis_url: str = "redis://localhost:6379/0"
    fake_redis: bool = False
    fake_llm: bool = False


def parse_keys(spec: str, users: dict) -> dict[str, Client]:
    """'key1:analyst,key2:director' -> {key: Client}; a user that is not in users.json is an error at the start."""
    out = {}
    for item in (x.strip() for x in (spec or "").split(",")):
        if not item:
            continue
        key, _, user = item.rpartition(":")
        if not key or user not in users:
            raise SystemExit(f"API_KEYS: {item.split(':')[-1]!r} is not a user of data/agent/users.json "
                             f"(the format is key:user, users: {', '.join(users)})")
        out[key] = Client(key_id(key), user, users[user]["name"], tuple(users[user]["clusters"]))
    return out


def from_toml() -> dict:
    with (ROOT / "config.toml").open("rb") as f:
        return tomllib.load(f).get("api", {})


def load() -> ApiSettings:
    cfg = from_toml()
    users = json.loads((AGENT_DATA / "users.json").read_text(encoding="utf-8"))
    s = ApiSettings(**{k: v for k, v in cfg.items() if k in ApiSettings.__dataclass_fields__})
    s.monitor_users = tuple(s.monitor_users)
    s.keys = parse_keys(os.getenv("API_KEYS", ""), users)
    s.rate_per_minute = int(os.getenv("API_RATE_PER_MINUTE", s.rate_per_minute))
    s.budget_usd_per_day = float(os.getenv("API_BUDGET_USD_PER_DAY", s.budget_usd_per_day))
    s.redis_url = os.getenv("REDIS_URL", s.redis_url)
    s.fake_redis = os.getenv("USE_FAKEREDIS", "0") == "1"
    s.fake_llm = os.getenv("AGRO_FAKE_LLM", "0") == "1"
    return s
