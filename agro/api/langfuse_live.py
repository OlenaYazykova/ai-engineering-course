"""The live traces of the API in Langfuse (homework 4, step 4): one request -> one trace, sent in a thread
(observe.request_done runs send_langfuse through asyncio.to_thread), so the blocking calls here never block the event
loop; the export of the SDK itself runs in the background. Without the keys of Langfuse nothing is sent.
"""

import logging
import os
import time

from ..agent import pii

log = logging.getLogger("agro.api.observe")

def mask_otel_spans(*, params):
    """The export hook of Langfuse: every string attribute of every span is masked once more (pii.py)."""
    from langfuse.types import MaskOtelSpansResult, OtelSpanPatch

    patches = {}
    for ident, span in params.spans.items():
        changed = {}
        for k, v in (span.attributes or {}).items():
            if isinstance(v, str):
                m = pii.masked(v)
                if m != v:
                    changed[k] = m
        if changed:
            patches[ident] = OtelSpanPatch(set_attributes=changed)
    return MaskOtelSpansResult(span_patches=patches)


def open_langfuse():
    """A client of Langfuse when its keys are in the environment, else None (the JSON log is enough)."""
    if not (os.getenv("LANGFUSE_PUBLIC_KEY") and os.getenv("LANGFUSE_SECRET_KEY")):
        return None
    try:
        from langfuse import Langfuse
        return Langfuse(host=os.getenv("LANGFUSE_HOST") or "https://cloud.langfuse.com", mask_otel_spans=mask_otel_spans)
    except Exception:                                   # noqa: BLE001
        log.exception("Langfuse is not available: the JSON log only")
        return None


ORDER_GAP = 0.002               # s between two observations of one trace: Langfuse orders them by their start


def _end_after(ms) -> int:
    """The end of an observation that has just started and took `ms` milliseconds (nanoseconds since the epoch)."""
    return time.time_ns() + int((ms or 0) * 1_000_000)


def send_langfuse(lf, rec: dict, trace: dict) -> None:
    """One request -> one Langfuse trace, in the order of the request: the input rail, then every call of the model
    with the tools it asked for, then the output rail and the checks of the answer. Langfuse sets the start of an
    observation when it is created, so they are created in that order, 2 ms apart (in the background thread of the
    export); the durations are the measured ones. `input` of the usage is the tokens not from the prompt cache (Langfuse
    adds `cache_read_input_tokens` to it). Never raises."""
    try:
        from langfuse import propagate_attributes

        tid = lf.create_trace_id(seed=rec["trace_id"])
        with propagate_attributes(trace_name=f"api {rec['kind']}", user_id=rec["key_id"], tags=[rec["outcome"]],
                                  metadata={"trace_id": rec["trace_id"], "outcome": rec["outcome"],
                                            "cached": str(rec["cached"])}):
            root = lf.start_observation(trace_context={"trace_id": tid}, name="request", as_type="agent",
                                        input=rec["question"], output=rec["answer"],
                                        metadata={"stop": rec["stop"], "usd": rec["usd"], "guards": rec["guards"]},
                                        level="WARNING" if rec["outcome"] != "answer" else None)
            guards = rec["guards"]

            def event(name):
                if name in guards:
                    g = guards[name]
                    root.create_event(name=f"guard: {name}", metadata=g if isinstance(g, dict) else {"result": g})
                    time.sleep(ORDER_GAP)

            event("input")
            for step in rec["model_calls"]:
                gen = root.start_observation(name=f"model, step {step['n']}", as_type="generation", model=step.get("model") or rec["model"],
                                             usage_details={"input": (step["tokens_in"] or 0) - (step.get("tokens_cached") or 0),
                                                            "output": step["tokens_out"] or 0,
                                                            "cache_read_input_tokens": step.get("tokens_cached") or 0},
                                             metadata={"ms": step["ms"]})
                gen.end(end_time=_end_after(step["ms"]))
                time.sleep(ORDER_GAP)
                for c in (c for c in rec["tools"] if c.get("step") == step["n"]):
                    tool = root.start_observation(name=c["name"], as_type="tool",
                                                  metadata={k: v for k, v in c.items() if k != "name"},
                                                  level=None if c["status"] == "ok" else "WARNING")
                    tool.end(end_time=_end_after(c.get("ms")))
                    time.sleep(ORDER_GAP)
            event("output")
            event("checks_of_the_answer")
            root.end(end_time=_end_after(rec["seconds"] * 1000))
    except Exception:                                   # noqa: BLE001 - Langfuse down is not a failed request
        log.exception("Langfuse export of %s failed", rec.get("trace_id"))
