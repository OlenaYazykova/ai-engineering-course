"""What would make the reranker faster with the same scores (homework 4, step 2): a free check, no model API.

    python -m agro.rag.rerank_probe                     # make rag-rerank-probe   -> results/bench/rerank_probe.md

The reranker (bge-reranker-v2-m3, ONNX on CPU through fastembed) reads the 20 pairs "question + candidate" of a
question in one batch, every pair padded to the longest of the batch. Two changes would not change what it computes:
  1. padding: the pairs sorted by length and read in small batches, so a short pair is not padded to the longest one;
  2. threads: the number of threads of the ONNX session (fastembed leaves it to onnxruntime when it is not given).
This script measures, on the questions of the evals of homework 2 (dev and test) and their real candidates:
  - the tokens of the pairs: the real ones (the attention mask; the tokenizer of fastembed pads a batch itself, so the
    length of an encoding is not its real length) and the ones computed with padding, in one batch and in sorted
    batches of each size of --batches;
  - on `sample` questions: the scores and the time of one batch against sorted batches of each size (the largest
    difference of a score, whether the top 5 of a question changed);
  - on the longest question (--threads, "none" skips it): the time with 1, 2, 4, ... threads against the default.
The same scores means: the top 5 of every question is the same and the search metrics of the gate do not move
(`make evals-search` confirms it on every question). Nothing is written but the report.
"""

import argparse
import gc
import os
import statistics
import time

from ..common.settings import MODELS_DIR, ROOT, use_local_model_dirs
from .search import RERANKERS, Retriever, rerank_sorted

OUT = ROOT / "results" / "bench" / "rerank_probe.md"


def padded(lengths: list[int], batch: int, sort: bool) -> int:
    """Tokens computed for these pairs: every batch padded to its longest pair."""
    ls = sorted(lengths) if sort else list(lengths)
    return sum(max(ls[i:i + batch]) * len(ls[i:i + batch]) for i in range(0, len(ls), batch))


def top5(scores: list[float]) -> list[int]:
    return sorted(range(len(scores)), key=lambda i: -scores[i])[:5]


def real_lengths(tokenizer, query: str, texts: list[str]) -> list[int]:
    """The real tokens of every pair: its attention mask (the encodings of a batch are padded to the longest)."""
    return [sum(e.attention_mask) for e in tokenizer.encode_batch([(query, t) for t in texts])]


def sorted_scores(encoder, query: str, texts: list[str], batch: int) -> list[float]:
    """The scores as the search computes them with rerank_batch = batch (search.rerank_sorted)."""
    return rerank_sorted(encoder, query, texts, batch)


def physical_cores() -> int | None:
    try:
        cores = {(line.split(":")[1].strip()) for line in open("/proc/cpuinfo") if line.startswith("core id")}
        sockets = {line.split(":")[1].strip() for line in open("/proc/cpuinfo") if line.startswith("physical id")}
        return len(cores) * max(len(sockets), 1)
    except OSError:
        return None


def candidates(retriever: Retriever, questions: list[str]) -> list[tuple[str, list[str]]]:
    """The candidates the reranker gets for each question (hybrid search with the filters of the question)."""
    out = []
    for q in questions:
        hits = retriever.search(q, k=retriever.rerank_top, method="hybrid", auto_filters=True)
        out.append((q, [h.chunk.for_embedding() for h in hits]))
    return out


def timed(fn, repeats: int = 2):
    best, result = None, None
    for _ in range(repeats):
        t = time.perf_counter()
        result = fn()
        best = min(best or 1e9, time.perf_counter() - t)
    return best, result


def main(argv=None) -> None:
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    from .testset import load

    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--batches", default="2,4,8", help="sizes of the sorted batches to compare with one batch")
    p.add_argument("--sample", type=int, default=8, help="questions for the check of the scores and the time")
    p.add_argument("--threads", default="", help="threads to try on the longest question (default: 1, 2, 4, the "
                                                   "physical and the logical cores; none: skip)")
    args = p.parse_args(argv)
    use_local_model_dirs()

    retriever = Retriever()
    questions = [q["question"] for s in ("dev", "test") for q in load(s)]
    found = candidates(retriever, questions)
    pairs = [(q, texts) for q, texts in found if texts]   # no candidate (a filter left nothing): no reranking
    name = RERANKERS[retriever.reranker_key]
    print(f"{len(pairs)} questions with candidates ({len(found) - len(pairs)} without), up to "
          f"{retriever.rerank_top} candidates each, reranker {name}")

    encoder = TextCrossEncoder(name, cache_dir=str(MODELS_DIR / "fastembed"))       # as the search creates it
    tokenizer = encoder.model.tokenizer
    batches = [int(x) for x in args.batches.split(",") if x.strip()]
    per_question = [real_lengths(tokenizer, q, texts) for q, texts in pairs]
    real = sum(sum(ls) for ls in per_question)
    one = sum(padded(ls, len(ls), sort=False) for ls in per_question)
    # the search sorts the pairs by the length of the text (no second tokenization): the same order here
    by_chars = [[ls[i] for i in sorted(range(len(texts)), key=lambda i: len(texts[i]))]
                for ls, (_, texts) in zip(per_question, pairs)]
    small = {b: sum(padded(ls, b, sort=False) for ls in by_chars) for b in batches}
    print(f"tokens: real {real}, one batch {one} (padding {1 - real / one:.0%}), "
          + ", ".join(f"sorted by {b}: {small[b]} (padding {1 - real / small[b]:.0%})" for b in batches))

    sample = sorted(range(len(pairs)), key=lambda i: -max(per_question[i]))[:args.sample]   # the longest pairs
    rows = []
    for i in sample:
        q, texts = pairs[i]
        t_one, a = timed(lambda: [float(s) for s in encoder.rerank(q, texts)])
        row = {"q": q[:60], "one": t_one, "by": {}}
        for b in batches:
            t, s_ = timed(lambda: sorted_scores(encoder, q, texts, b))
            row["by"][b] = (t, max(abs(x - y) for x, y in zip(a, s_)), top5(a) == top5(s_))
        rows.append(row)
        print(f"  one batch {t_one:5.1f} s | " + " | ".join(
            f"by {b}: {t:5.1f} s, diff {d:.0e}, top 5 {'same' if same else 'CHANGED'}" for b, (t, d, same) in row["by"].items()))

    threads = []
    t_default = None
    if args.threads != "none":
        q, texts = pairs[sample[0]]
        t_default, base = timed(lambda: [float(s) for s in encoder.rerank(q, texts)])
        del encoder
        gc.collect()
        counts = [int(x) for x in args.threads.split(",") if x.strip()] or \
            sorted({1, 2, 4, physical_cores() or 1, os.cpu_count() or 1})
        for n in counts:
            enc = TextCrossEncoder(name, cache_dir=str(MODELS_DIR / "fastembed"), threads=n)
            t, s_ = timed(lambda: [float(x) for x in enc.rerank(q, texts)])
            threads.append((n, t, max(abs(x - y) for x, y in zip(base, s_)), top5(base) == top5(s_)))
            print(f"  threads {n}: {t:.1f} s (default {t_default:.1f} s)")
            del enc
            gc.collect()

    lens = [x for ls in per_question for x in ls]
    lines = ["# The reranker: padding and threads (homework 4, step 2)", "",
             f"Reranker {name} (ONNX, CPU, fastembed); {len(pairs)} questions of the evals of homework 2 (dev + test) "
             f"with candidates ({len(found) - len(pairs)} without: a filter left none), up to {retriever.rerank_top} "
             f"candidates each. CPU: {os.cpu_count()} logical, {physical_cores()} physical cores; fastembed creates "
             f"the session without a number of threads (onnxruntime decides).", "",
             "## Tokens of the pairs (real: the attention mask)", "",
             "| | tokens computed | of them padding |", "|---|---|---|",
             f"| real | {real} | |",
             f"| one batch of {retriever.rerank_top} (now) | {one} | {1 - real / one:.0%} |"]
    lines += [f"| sorted, batches of {b} | {small[b]} | {1 - real / small[b]:.0%} |" for b in batches]
    lines += ["", f"A pair: median {statistics.median(lens):.0f} real tokens, shortest {min(lens)}, longest {max(lens)}.",
              "", f"## Sorted batches against one batch: {len(sample)} questions with the longest pairs", "",
              "| question | one batch, s | " + " | ".join(f"by {b}, s" for b in batches) + " | scores |",
              "|---|---|" + "---|" * len(batches) + "---|"]
    for r in rows:
        same = all(v[2] for v in r["by"].values())
        worst = max(v[1] for v in r["by"].values())
        lines.append(f"| {r['q']} | {r['one']:.1f} | " + " | ".join(f"{v[0]:.1f}" for v in r["by"].values())
                     + f" | {'top 5 same' if same else 'top 5 CHANGED'}, largest difference {worst:.0e} |")
    total = sum(r["one"] for r in rows)
    lines += ["", "Total, one batch: " + f"{total:.1f} s; " + "; ".join(
        f"sorted by {b}: {sum(r['by'][b][0] for r in rows):.1f} s ({100 * (sum(r['by'][b][0] for r in rows) / total - 1):+.0f} %)"
        for b in batches) + "."]
    if threads:
        lines += ["", "## Threads of the ONNX session (the question with the longest pairs, one batch)", "",
                  "| threads | s | largest difference of a score | top 5 |", "|---|---|---|---|",
                  f"| default (onnxruntime) | {t_default:.1f} | | |"]
        lines += [f"| {n} | {t:.1f} | {d:.0e} | {'same' if same else 'CHANGED'} |" for n, t, d, same in threads]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"written: {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
