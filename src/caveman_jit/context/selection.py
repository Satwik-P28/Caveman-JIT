"""Information-theoretic proxy context selection: CELF submodular facility-location + 5 baselines."""

from __future__ import annotations

import heapq
import math
import re
from collections import Counter
from typing import Any

from .filters import approx_tokens, filter_tool_output

_TOKEN_RE = re.compile(r"[a-zA-Z0-9_]+")


def _tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN_RE.findall(text)]


def _tfidf_vectors(docs: list[str]) -> tuple[list[dict[str, float]], dict[str, float]]:
    n = max(1, len(docs))
    tfs = [Counter(_tokenize(d)) for d in docs]
    df: Counter[str] = Counter()
    for tf in tfs:
        for tok in tf:
            df[tok] += 1
    idf = {tok: math.log((n + 1) / (c + 1)) + 1.0 for tok, c in df.items()}
    vecs: list[dict[str, float]] = []
    for tf in tfs:
        v = {tok: cnt * idf[tok] for tok, cnt in tf.items()}
        norm = math.sqrt(sum(val * val for val in v.values())) or 1.0
        vecs.append({tok: val / norm for tok, val in v.items()})
    return vecs, idf


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(val * b.get(tok, 0.0) for tok, val in a.items())


def select_context_celf_submodular(
    query: str,
    items: list[dict[str, Any]],
    token_budget: int,
) -> list[dict[str, Any]]:
    """CELF lazy-greedy budgeted monotone submodular facility-location selector (Proposition 5).

    Uses TF-IDF cosine similarity as an explicit observable proxy for semantic coverage.
    """
    if not items or token_budget <= 0:
        return []
    docs = [str(it.get("text", "")) for it in items]
    vecs, _ = _tfidf_vectors([query] + docs)
    qvec, dvecs = vecs[0], vecs[1:]
    costs = [max(1, int(it.get("tokens") or approx_tokens(d))) for it, d in zip(items, docs)]
    n = len(items)
    # Query-weighted importance of each universe atom u (pure cosine similarity; no noisy floor)
    mu = [max(0.0, _cosine(qvec, dv)) for dv in dvecs]
    if sum(mu) == 0.0:
        mu = [1.0] * n
    sim = [[_cosine(dvecs[u], dvecs[s]) for s in range(n)] for u in range(n)]

    # Track best feasible singleton for Khuller-Moss-Naor (1999) guarantee
    best_single_idx = -1
    best_single_val = -1.0
    for s in range(n):
        if costs[s] <= token_budget:
            sval = sum(mu[u] * sim[u][s] for u in range(n))
            if sval > best_single_val:
                best_single_val = sval
                best_single_idx = s

    best_cov = [0.0] * n
    # Max-heap storing (-marginal_gain_per_cost, item_idx, last_updated_iter)
    heap: list[tuple[float, int, int]] = []
    for s in range(n):
        if costs[s] <= token_budget:
            gain = sum(mu[u] * sim[u][s] for u in range(n))
            heapq.heappush(heap, (-(gain / costs[s]), s, -1))

    selected: list[int] = []
    selected_set: set[int] = set()
    used_budget = 0
    iteration = 0

    while heap:
        neg_ratio, s, last_iter = heapq.heappop(heap)
        if s in selected_set or used_budget + costs[s] > token_budget:
            continue
        if last_iter == iteration:
            selected.append(s)
            selected_set.add(s)
            used_budget += costs[s]
            for u in range(n):
                if sim[u][s] > best_cov[u]:
                    best_cov[u] = sim[u][s]
            iteration += 1
        else:
            gain = sum(mu[u] * max(0.0, sim[u][s] - best_cov[u]) for u in range(n))
            heapq.heappush(heap, (-(gain / costs[s]), s, iteration))

    greedy_val = sum(mu[u] * best_cov[u] for u in range(n))
    if best_single_idx >= 0 and best_single_val > greedy_val:
        return [items[best_single_idx]]
    return [items[i] for i in selected]


def select_context_baseline(
    method: str,
    query: str,
    items: list[dict[str, Any]],
    token_budget: int,
) -> list[dict[str, Any]]:
    """Run any of the 6 context-selection strategies for controlled comparison."""
    if method == "full":
        return list(items)
    if method == "fixed_truncation":
        out, used = [], 0
        for it in items:
            c = max(1, int(it.get("tokens") or approx_tokens(str(it.get("text", "")))))
            if used + c > token_budget:
                break
            out.append(it)
            used += c
        return out
    if method == "bm25_keyword":
        qtoks = set(_tokenize(query))
        scored = []
        for idx, it in enumerate(items):
            dtoks = Counter(_tokenize(str(it.get("text", ""))))
            score = sum(dtoks[t] / (dtoks[t] + 1.5) for t in qtoks if t in dtoks)
            scored.append((score, idx))
        scored.sort(key=lambda x: (-x[0], x[1]))
        out, used = [], 0
        for _, idx in scored:
            it = items[idx]
            c = max(1, int(it.get("tokens") or approx_tokens(str(it.get("text", "")))))
            if used + c <= token_budget:
                out.append(it)
                used += c
        return out
    if method == "tfidf_semantic":
        docs = [str(it.get("text", "")) for it in items]
        vecs, _ = _tfidf_vectors([query] + docs)
        qvec, dvecs = vecs[0], vecs[1:]
        scored = sorted(((_cosine(qvec, dv), i) for i, dv in enumerate(dvecs)), reverse=True)
        out, used = [], 0
        for _, idx in scored:
            it = items[idx]
            c = max(1, int(it.get("tokens") or approx_tokens(str(it.get("text", "")))))
            if used + c <= token_budget:
                out.append(it)
                used += c
        return out
    if method == "deterministic_structured":
        out, used = [], 0
        for it in items:
            filt = filter_tool_output(str(it.get("text", "")), max_lines=20)["text"]
            c = approx_tokens(filt)
            if used + c <= token_budget:
                copied = dict(it)
                copied["text"] = filt
                copied["tokens"] = c
                out.append(copied)
                used += c
        return out
    if method == "celf_submodular":
        return select_context_celf_submodular(query, items, token_budget)
    if method == "cache_aware":
        return select_context_cache_aware(query, items, token_budget)
    if method == "simulated_summary":
        # Non-LLM extractive lead+signal compression proxy labeled explicitly as simulated
        out, used = [], 0
        for it in items:
            lines = str(it.get("text", "")).splitlines()
            summary = f"[extractive_summary] {' | '.join(ln.strip() for ln in lines[:2] if ln.strip())[:220]}"
            c = approx_tokens(summary)
            if used + c <= token_budget:
                copied = dict(it)
                copied["text"] = summary
                copied["tokens"] = c
                out.append(copied)
                used += c
        return out
    raise ValueError(f"Unknown context selection method: {method!r}")


def select_context_cache_aware(
    query: str,
    items: list[dict[str, Any]],
    token_budget: int,
    *,
    active_deps: set[str] | None = None,
    dedup_threshold: float = 0.95,
    use_subword_cost: bool = True,
) -> list[dict[str, Any]]:
    """Prefix-stable, deduplicated, dependency-boosted budgeted context selection.

    Grounded in CAPC / Don't Break the Cache:
      1. Deduplicates near-identical artifacts (Jaccard token similarity >= dedup_threshold
         with identical numeric/line literals so distinct error lines are never collapsed).
      2. Boosts relevance of items matching active dependency/file tags while preserving
         monotone submodularity of the lazy-greedy CELF selector.
      3. Restores canonical monotonic `seq_id`/index order at output so prefix KV cache
         blocks remain invariant across turns while newly retrieved evidence appends at tail.
    """
    from .filters import approx_subword_tokens

    if not items or token_budget <= 0:
        return []

    tok_fn = approx_subword_tokens if use_subword_cost else approx_tokens
    active_deps = active_deps or set()

    # Step 1: Numeric-preserving normalized Jaccard deduplication retaining original seq indices
    deduped: list[dict[str, Any]] = []
    seen_sigs: list[tuple[set[str], tuple[str, ...]]] = []
    for orig_idx, it in enumerate(items):
        txt = str(it.get("text", ""))
        tok_list = _tokenize(txt)
        toks = set(tok_list)
        nums = tuple(t for t in tok_list if any(ch.isdigit() for ch in t))
        is_dup = False
        if toks:
            for prev_toks, prev_nums in seen_sigs:
                if nums != prev_nums:
                    continue
                inter = len(toks & prev_toks)
                union = len(toks | prev_toks)
                if union > 0 and (inter / union) >= dedup_threshold:
                    is_dup = True
                    break
        if is_dup:
            continue
        seen_sigs.append((toks, nums))
        copied = dict(it)
        copied.setdefault("_orig_seq", int(it.get("seq_id", orig_idx)))
        copied["tokens"] = max(1, int(it.get("tokens") or tok_fn(txt)))
        deduped.append(copied)

    if not deduped:
        return []

    docs = [str(it.get("text", "")) for it in deduped]
    vecs, _ = _tfidf_vectors([query] + docs)
    qvec, dvecs = vecs[0], vecs[1:]
    n = len(deduped)
    costs = [int(it["tokens"]) for it in deduped]
    sim = [[_cosine(dvecs[u], dvecs[s]) for s in range(n)] for u in range(n)]

    mu: list[float] = []
    for i, it in enumerate(deduped):
        rel = max(0.0, _cosine(qvec, dvecs[i]))
        item_deps = set(it.get("deps", ()))
        if "file" in it and it["file"]:
            item_deps.add(str(it["file"]))
        dep_bonus = 1.5 if (active_deps and (item_deps & active_deps)) else 1.0
        mu.append(rel * dep_bonus)
    if sum(mu) == 0.0:
        mu = [1.5 if (active_deps and (set(it.get("deps", ())) & active_deps)) else 1.0 for it in deduped]

    best_single_idx = -1
    best_single_val = -1.0
    for s in range(n):
        if costs[s] <= token_budget:
            sval = sum(mu[u] * sim[u][s] for u in range(n))
            if sval > best_single_val:
                best_single_val = sval
                best_single_idx = s

    best_cov = [0.0] * n
    heap: list[tuple[float, int, int]] = []
    for s in range(n):
        if costs[s] <= token_budget:
            gain = sum(mu[u] * sim[u][s] for u in range(n))
            heapq.heappush(heap, (-(gain / costs[s]), s, -1))

    selected: list[int] = []
    selected_set: set[int] = set()
    used_budget = 0
    iteration = 0
    while heap:
        _, s, last_iter = heapq.heappop(heap)
        if s in selected_set or used_budget + costs[s] > token_budget:
            continue
        if last_iter == iteration:
            selected.append(s)
            selected_set.add(s)
            used_budget += costs[s]
            for u in range(n):
                if sim[u][s] > best_cov[u]:
                    best_cov[u] = sim[u][s]
            iteration += 1
        else:
            gain = sum(mu[u] * max(0.0, sim[u][s] - best_cov[u]) for u in range(n))
            heapq.heappush(heap, (-(gain / costs[s]), s, iteration))

    greedy_val = sum(mu[u] * best_cov[u] for u in range(n))
    if best_single_idx >= 0 and best_single_val > greedy_val:
        chosen = [deduped[best_single_idx]]
    else:
        chosen = [deduped[i] for i in selected]

    # Step 3: Preserve chronological/append-only prefix stability
    chosen.sort(key=lambda it: (int(it.get("_orig_seq", 0)), str(it.get("id", ""))))
    for it in chosen:
        it.pop("_orig_seq", None)
    return chosen

