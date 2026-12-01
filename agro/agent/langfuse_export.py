"""A saved run of the task set (evals/agent/results/<tag>/) sent to Langfuse, without calling the model.

Every task run becomes a trace: the requests of the user are spans, the steps of the model are generations
(tokens and cost), the calls of the tools are tool observations (arguments, result, status, time), and the
checks of the task become scores (pass and the groups answer / path / effects). The traces of one run share
a session (`<tag>/<split>`), so a run can be filtered and two runs compared in the Langfuse UI.

The keys come from .env (LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_HOST); without them nothing is
sent. The agent itself does not depend on Langfuse. Times: Langfuse sets the start of an observation when it
is sent, so the start is the time of the export; the durations (a tool call, a request) are the recorded ones.
"""

import json
import os
import time

from .evals import RESULTS

KEYS = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY")
RESULT_CHARS = 8000          # a tool result longer than this is cut in the trace (the file keeps all of it)


def _prices(model: str) -> tuple[float, float]:
    """USD per 1M tokens (input, output) of the model of the run, from config.toml [models.*]."""
    import tomllib

    from ..common.settings import ROOT

    with (ROOT / "config.toml").open("rb") as f:
        models = tomllib.load(f)["models"]
    for cfg in models.values():
        if cfg.get("model") == model:
            return cfg.get("price_in", 0.0), cfg.get("price_out", 0.0)
    return 0.0, 0.0


def _json(text):
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return text


def _cut(text):
    if isinstance(text, str) and len(text) > RESULT_CHARS:
        return text[:RESULT_CHARS] + f" … [{len(text) - RESULT_CHARS} more characters in the trace file]"
    return text


def _end_after(ms: float) -> int:
    """The end of an observation that has just started and took `ms` milliseconds (nanoseconds since the epoch)."""
    return time.time_ns() + int(ms * 1_000_000)


def export_trace(lf, result: dict, meta: dict, name: str, prices: tuple[float, float]) -> str:
    """One task run (a trace file of the run) -> one Langfuse trace with its scores. Returns the trace id."""
    from langfuse import propagate_attributes

    task, score = result["task"], result["score"]
    trace_id = lf.create_trace_id(seed=f"{meta['tag']}/{meta['split']}/{name}")
    asks = [t for t in result["traces"] if "answer" in t]
    status = "pass" if score["pass"] else "fail"
    attrs = {"run": meta["tag"], "split": meta["split"], "task": task["id"], "kind": task["kind"],
             "repeat": name.rsplit("-r", 1)[1], "model": meta["model"], "prompt": meta["system"],
             "tools": meta["tools"], "mcp_tools": str(meta.get("mcp_tools")), "result": status}
    with propagate_attributes(trace_name=name, session_id=f"{meta['tag']}/{meta['split']}", version=meta["tag"],
                              tags=[meta["tag"], meta["split"], task["kind"], status], metadata=attrs):
        root = lf.start_observation(trace_context={"trace_id": trace_id}, name=task["id"], as_type="agent",
                                    input=asks[0]["question"] if asks else None,
                                    output=asks[-1]["answer"] if asks else None,
                                    metadata={"failed": score["failed"]})
        n = 0
        for t in result["traces"]:
            if "feedback" in t:                                       # 👍 / 👎 of the user between the requests
                root.create_event(name="feedback", input=t["feedback"], metadata={"recorded": t.get("recorded")})
                continue
            n += 1
            ask = root.start_observation(name=f"request {n}", as_type="chain", input=t["question"],
                                         output=t["answer"],
                                         metadata={"stop": t["stop"], "partial": t["partial"],
                                                   "checks": t.get("checks"), "usd": t["usd"],
                                                   "completed_by_code": t.get("completed_by_code")},
                                         level="WARNING" if t["stop"] != "answer" else None)
            calls = t.get("tool_calls", [])
            for i, step in enumerate(t.get("steps", []), 1):
                tin, tout = step.get("tokens_in", 0), step.get("tokens_out", 0)
                gen = ask.start_observation(
                    name=f"model, step {i}" + ("" if step.get("kind") == "model" else f" ({step.get('kind')})"),
                    as_type="generation", model=meta["model"],
                    output=step.get("content") or {"tool_calls": step.get("tool_calls")},
                    usage_details={"input": tin, "output": tout},
                    cost_details={"input": tin * prices[0] / 1e6, "output": tout * prices[1] / 1e6})
                gen.end()
                for c in (c for c in calls if c.get("step") == i):
                    tool = ask.start_observation(
                        name=c["name"], as_type="tool", input=_json(c.get("args")), output=_cut(c.get("result")),
                        metadata={k: c.get(k) for k in ("status", "transport", "attempts", "guard", "injection")
                                  if c.get(k) is not None},
                        level=None if c.get("status") == "ok" else "WARNING",
                        status_message=None if c.get("status") == "ok" else c.get("status"))
                    tool.end(end_time=_end_after(c.get("ms") or 0))
            ask.end(end_time=_end_after(t["seconds"] * 1000))
        root.end()

    failed = ", ".join(score["failed"]) or None
    lf.create_score(trace_id=trace_id, name="pass", value=1.0 if score["pass"] else 0.0, data_type="BOOLEAN",
                    score_id=f"{trace_id}-pass", comment=failed)
    for group, ok in score.get("group", {}).items():
        lf.create_score(trace_id=trace_id, name=group, value=1.0 if ok else 0.0, data_type="BOOLEAN",
                        score_id=f"{trace_id}-{group}")
    lf.create_score(trace_id=trace_id, name="invented_numbers", value=1.0 if score.get("invented") else 0.0,
                    data_type="BOOLEAN", score_id=f"{trace_id}-invented")
    return trace_id


def export(tag: str, split: str = "", lf=None) -> int:
    """Every trace of the run `tag` (one split, or every split it has) -> Langfuse. Returns the number of traces."""
    from dotenv import load_dotenv

    from ..common.settings import ROOT

    out = RESULTS / tag
    splits = [split] if split else [s for s in ("dev", "test") if (out / "traces" / s).is_dir()]
    if not splits or not all((out / "traces" / s).is_dir() for s in splits):
        raise SystemExit(f"no traces in {out}/traces/{split or '<split>'}/")
    if lf is None:
        load_dotenv(ROOT / ".env")
        if not all(os.environ.get(k) for k in KEYS):
            print("Langfuse is not set up: add LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY and LANGFUSE_HOST to .env "
                  "(see .env.example). Nothing was sent.")
            return 0
        from langfuse import Langfuse

        lf = Langfuse(host=os.environ.get("LANGFUSE_HOST") or "https://cloud.langfuse.com")
        if not lf.auth_check():
            raise SystemExit("Langfuse: the keys in .env were not accepted (check LANGFUSE_HOST: EU or US region)")
    total = 0
    for s in splits:
        summary = json.loads((out / f"{s}.json").read_text(encoding="utf-8"))
        files = sorted((out / "traces" / s).glob("*.json"))
        meta = {"tag": tag, "split": s, "model": summary["model"], "system": summary["system"],
                "tools": summary["tools"], "mcp_tools": summary.get("mcp_tools")}
        prices = _prices(summary["model"])
        for f in files:
            export_trace(lf, json.loads(f.read_text(encoding="utf-8")), meta, f.stem, prices)
        total += len(files)
        print(f"{tag}/{s}: {len(files)} traces -> Langfuse (session {tag}/{s})")
    lf.flush()
    return total
