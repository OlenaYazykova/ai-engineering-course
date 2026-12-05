"""Everything the API keeps in Redis: the rate limit, the daily budget, the cache of answers, the conversations,
the batch jobs and the requests for confirmation. Keys carry the id of the API key, never the key.

    rl:<key_id>:<minute>          INCR + EXPIRE in one MULTI: requests of the minute (fixed window)
    budget:<key_id>:<YYYY-MM-DD>  INCRBYFLOAT + EXPIRE in one MULTI: $ of the day (UTC), reserved before a request
    cache:<sha256>                an answer (JSON), with a TTL
    session:<key_id>:<id>         a conversation: the history and the tool calls of its earlier questions, with a TTL
    session-lock:<key_id>:<id>    SET NX EX: one question of a conversation at a time
    job:<id>                      the state of a batch job (JSON), with a TTL
    approval:<id>, approvals:<key_id>   a side effect that waits for a person, and the list of them of a key

Why INCR and EXPIRE in one transaction: if the process stops between them, the counter is left without a TTL and
the client gets 429 forever (Redis docs, the rate limiter pattern). The same for the budget.
"""

import json
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

DAY = 86400


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def seconds_to_midnight(now: datetime | None = None) -> int:
    now = now or utc_now()
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(int((midnight - now).total_seconds()), 1)


@dataclass
class Reservation:
    key: str
    usd: float


class Store:
    def __init__(self, redis, settings):
        self.r = redis
        self.s = settings

    # ------------------------------------------------------------ rate limit
    async def count_request(self, key_id: str, now: float | None = None, n: int = 1) -> tuple[int, int]:
        """Counts this request (a batch of n questions counts as n); (requests of the minute, seconds to the end of
        the minute)."""
        now = time.time() if now is None else now
        key = f"rl:{key_id}:{int(now // 60)}"
        async with self.r.pipeline(transaction=True) as p:
            p.incrby(key, n)
            p.expire(key, 60)
            count, _ = await p.execute()
        return int(count), max(60 - int(now % 60), 1)

    async def requests_this_minute(self, key_id: str) -> int:
        return int(await self.r.get(f"rl:{key_id}:{int(time.time() // 60)}") or 0)

    # ------------------------------------------------------------ budget
    async def budget_used_all(self) -> dict[str, float]:
        """$ used today per key id (the saturation of the budget, GET /api/stats)."""
        out = {}
        async for key in self.r.scan_iter(match=f"budget:*:{utc_now().date().isoformat()}"):
            out[key.split(":")[1]] = round(float(await self.r.get(key) or 0.0), 5)
        return out

    def _budget_key(self, key_id: str) -> str:
        return f"budget:{key_id}:{utc_now().date().isoformat()}"

    async def reserve(self, key_id: str, usd: float) -> Reservation | None:
        """Reserves the most one request may cost (max_usd of the agent) before it runs: twenty requests at once
        cannot spend past the budget, because each one is counted before it starts. None: the budget is used up."""
        key = self._budget_key(key_id)
        async with self.r.pipeline(transaction=True) as p:
            p.incrbyfloat(key, usd)
            p.expire(key, 2 * DAY)
            total, _ = await p.execute()
        if float(total) > self.s.budget_usd_per_day + 1e-9:
            await self.r.incrbyfloat(key, -usd)          # not spent: given back
            return None
        return Reservation(key, usd)

    async def settle(self, res: Reservation, actual_usd: float) -> None:
        """The reservation becomes the real cost (0 for an answer from the cache)."""
        async with self.r.pipeline(transaction=True) as p:
            p.incrbyfloat(res.key, actual_usd - res.usd)
            p.expire(res.key, 2 * DAY)
            await p.execute()

    async def used_today(self, key_id: str) -> float:
        return round(float(await self.r.get(self._budget_key(key_id)) or 0.0), 6)

    # ------------------------------------------------------------ cache of answers
    async def cache_get(self, key: str) -> dict | None:
        raw = await self.r.get(f"cache:{key}")
        return json.loads(raw) if raw else None

    async def cache_set(self, key: str, value: dict) -> None:
        await self.r.set(f"cache:{key}", json.dumps(value, ensure_ascii=False), ex=self.s.cache_ttl_seconds)

    async def stale_get(self, key: str) -> dict | None:
        raw = await self.r.get(f"stale:{key}")
        return json.loads(raw) if raw else None

    async def stale_set(self, key: str, value: dict) -> None:
        """The last good answer to a question, kept longer than the cache: the honest degradation when no model
        answers (failover.py). Its key has no date: yesterday's answer is found today."""
        await self.r.set(f"stale:{key}", json.dumps(value, ensure_ascii=False), ex=self.s.stale_ttl_seconds)

    # ------------------------------------------------------------ conversations
    async def session_get(self, key_id: str, sid: str) -> dict:
        raw = await self.r.get(f"session:{key_id}:{sid}")
        return json.loads(raw) if raw else {"history": [], "calls": []}

    async def session_set(self, key_id: str, sid: str, state: dict) -> None:
        await self.r.set(f"session:{key_id}:{sid}", json.dumps(state, ensure_ascii=False),
                         ex=self.s.session_ttl_seconds)

    async def session_lock(self, key_id: str, sid: str, seconds: int) -> bool:
        return bool(await self.r.set(f"session-lock:{key_id}:{sid}", "1", nx=True, ex=seconds))

    async def session_unlock(self, key_id: str, sid: str) -> None:
        await self.r.delete(f"session-lock:{key_id}:{sid}")

    # ------------------------------------------------------------ batch jobs
    async def job_get(self, job_id: str) -> dict | None:
        raw = await self.r.get(f"job:{job_id}")
        return json.loads(raw) if raw else None

    async def job_set(self, job: dict) -> None:
        job["updated_at"] = utc_now().isoformat(timespec="seconds")
        await self.r.set(f"job:{job['job_id']}", json.dumps(job, ensure_ascii=False), ex=self.s.job_ttl_seconds)

    async def jobs_unfinished(self) -> list[dict]:
        out = []
        async for key in self.r.scan_iter(match="job:*"):
            raw = await self.r.get(key)
            job = json.loads(raw) if raw else None
            if job and job["status"] in ("queued", "running"):
                out.append(job)
        return out

    async def jobs_in_queue(self) -> int:
        return len(await self.jobs_unfinished())

    # ------------------------------------------------------------ requests for confirmation
    async def approval_get(self, approval_id: str) -> dict | None:
        raw = await self.r.get(f"approval:{approval_id}")
        return json.loads(raw) if raw else None

    async def approval_set(self, a: dict) -> None:
        async with self.r.pipeline(transaction=True) as p:
            p.set(f"approval:{a['id']}", json.dumps(a, ensure_ascii=False), ex=7 * DAY)
            p.sadd(f"approvals:{a['key_id']}", a["id"])
            p.expire(f"approvals:{a['key_id']}", 7 * DAY)
            await p.execute()

    async def approvals_of(self, key_id: str) -> list[dict]:
        ids = await self.r.smembers(f"approvals:{key_id}")
        out = [a for a in [await self.approval_get(i) for i in ids] if a]
        return sorted(out, key=lambda a: a["created_at"], reverse=True)
