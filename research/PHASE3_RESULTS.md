# Caveman JIT Phase III Empirical & Simulation Results (`v0.3.0-rc`)

> **Measurement Discipline:** Results strictly separate **(M)** measured local machine runs, **(S)** fixed-seed (`20261224`) policy/cost simulations, and **(P)** live host CLI evaluations (`PENDING_LIVE_HOST_RUN` since `claude`, `codex`, and `gemini` CLIs are absent in this VM). Raw machine output: [`benchmarks/results/phase3_results.json`](results/phase3_results.json) (protocol frozen in [`PHASE3_RESEARCH_PROTOCOL.md`](PHASE3_RESEARCH_PROTOCOL.md)). Phase I (`latest.json`) and Phase II (`phase2_baselines.json`) remain untouched.

## 1. Suite B1 — Native Execution vs Strongest Local Baselines (M)

### 1.1 Parameter Sweep (`sci.param_sweep` Vectorized NumPy vs Baselines, `sin(x)*cos(y) + x**2`)
| Grid $N$ | Phase III `cjit` (`numpy_vectorized`) | Raw NumPy | Python List Comp | Scalar AST Eval | Speedup vs Python Comp | Wrapper Tax vs Raw NumPy |
|---:|---:|---:|---:|---:|---:|---:|
| `100` | `1.022 ms` | `0.172 ms` | `0.049 ms` | `1.683 ms` | `0.05x` (slower) | `5.94x` |
| `992` | `0.863 ms` | `0.124 ms` | `0.206 ms` | `14.335 ms` | `0.24x` (slower) | `6.96x` |
| `10,000` | `2.080 ms` | `0.739 ms` | `1.904 ms` | `133.684 ms` | `0.92x` (**`64.3x`** vs scalar AST) | `2.81x` |
| `99,856` | `14.769 ms` | `5.043 ms` | `19.665 ms` | n/a | **`1.33x`** (**`51.1x`** vs Phase II `754.37 ms`) | `2.93x` |

**Honest Interpretation:** At $N \le 1{,}000$, pure Python comprehensions (`0.049–0.206 ms`) beat `cjit` (`0.86–1.02 ms`) due to AST safety parsing and preview row materialization. By $N \approx 100\text{k}$, safe vectorized `cjit` outperforms pure Python loops (`14.77 ms` vs `19.67 ms`) and improves **`51.1x`** over Phase II scalar AST while paying a transparent `2.81x–2.93x` safety-wrapper tax over raw NumPy arrays.

### 1.2 Structured Repo Search & Batch Dispatch (`N=200`, 50% duplicate keys)
- **`swe.structured_search` (`PR_SET_DUMPABLE|CapabilityRegistry`, cap `50` hits on repo):** `cjit` (`backend='rg'`): `21.874 ms`; Python walk: `17.158 ms` (`0.78x` on this small repository because `rg` process spawn + JSON parse costs ~12 ms); raw `rg` CLI: `11.860 ms`.
- **200 Tiny `sci.param_sweep` Tasks (50% duplicates):** Sequential uncoalesced loop: `6.450 ms`; `execute_batch_async` (`concurrency=8`, `100` coalesced): `30.193 ms`; `execute_batch` threadpool (`100` coalesced): `33.334 ms`. On sub-50µs CPU micro-ops, async/threadpool synchronization overhead exceeds pure compute unless tasks involve real blocking I/O or heavier per-task work (`fast_inline_threshold=64` avoids thread dispatch on small batches).

## 2. Suite B2 — Startup Latency, Worker Daemon & Sustained Deterministic Throughput (M)

### 2.1 CLI Invocation Startup & IPC Latency (5–25 Paired Trials)
| Invocation Path | p50 | p95 | Min | Speedup vs Phase II `pyenv` |
|---|---:|---:|---:|---:|
| `pyenv_python3_cold` | `605.97 ms` | `624.87 ms` | `559.24 ms` | `1.00x` |
| `usr_python3_cold` | `335.32 ms` | `355.02 ms` | `331.27 ms` | `1.81x` |
| `usr_python3_S_cold` (`-S` skip site) | `237.14 ms` | `244.79 ms` | `222.12 ms` | `2.56x` |
| **`worker_cli_usr_S`** (`/usr/bin/python3 -S` -> `AF_UNIX` daemon) | **`83.99 ms`** | **`87.61 ms`** | **`82.98 ms`** | **`7.22x`** (`-86.1%`) |
| **`worker_direct_socket_rpc`** (warm client -> daemon) | **`12.84 ms`** | **`14.05 ms`** | **`12.21 ms`** | **`47.2x`** (`-97.9%`) |

### 2.2 Sustained In-Process Deterministic L0 Throughput (`model_calls = 0`)
| Ops (`n`) | Wall (`ms`) | CPU (`ms`) | Tasks / Min | Op p50 (`µs`) | Op p95 (`µs`) | Op p99 (`µs`) | Peak RSS (`MB`) |
|---:|---:|---:|---:|---:|---:|---:|---:|
| `100` | `4.127` | `4.128` | `1,453,873` | `32.41` | `102.92` | `141.12` | `43.67` |
| `1,000` | `32.851` | `32.608` | `1,826,439` | `27.15` | `52.28` | `110.77` | `43.67` |
| `10,000` | `355.059` | `344.197` | `1,689,860` | `27.23` | `62.82` | `144.23` | `48.55` |
| `100,000` | `3,323.634` | `3,299.774` | `1,805,253` | `26.89` | `43.27` | `95.76` | `162.40` |

## 3. Suite B3 — Incremental DAG Node Cache & KV-Stable Context Selection (M)

- **Incremental DAG Cache (`swe.repo_inventory` + `sci.param_sweep`, 25-file repo):**
  - Cold: `27.995 ms` (`hits=0`, `recomputed=2`).
  - Unchanged Warm: **`1.849 ms`** (**`15.1x` faster**, `hits=2`, `recomputed=0`).
  - 1-File Dirty (`mod_00.py` edited): **`4.977 ms`** (**`5.6x` faster**, `hits=1`, `recomputed=1` — only `FS_READ` inventory node recomputed!).
- **6-Method Context Selection (16 artifacts: 4 critical signal lines, 4 duplicates, 8 boilerplate noise; budget `140` tokens):**
  - `full`: recall `1.0`, `399` subword (`355` len/4), monotonic `1.0`.
  - `fixed_truncation`: recall `0.50`, `149` subword (`133` len/4), monotonic `1.0`.
  - `bm25_keyword`: recall `0.75`, `179` subword (`126` len/4), monotonic `1.0`.
  - `tfidf_semantic`: recall `0.75`, `179` subword (`127` len/4), monotonic `0.0` (breaks prefix cache!).
  - `celf_submodular`: recall `1.0`, `169` subword (`129` len/4), monotonic `0.0` (breaks prefix cache!).
  - **`cache_aware` (Phase III):** **recall `1.0`, `139` subword (`108` len/4), `selected=5`, monotonic `1.0`** — strictly achieves perfect critical recall at the lowest subword count while preserving bit-invariant append-only KV prefix ordering!

## 4. Suite B4 — Symmetric Unbiased Adaptive Routing & Pricing Sensitivity (`S`, 500 eps/regime)

Every skill policy pays symmetric skill amortization (`19.9` subword tokens/ep) and receives symmetric L0 access. Evaluated under **Flat** and **KV-Cache-Aware** (`c_read=0.10, c_write=1.0, c_out=5.0`, prefix=`4,000`) cost models:

| Regime | Policy | Flat Savings % | KV-Cache Savings % | Per-Ep KV % CI95 | Success % | Circuit Trips |
|---|---|---:|---:|---|---:|---:|
| `repeated_heavy_80pct` | `never_compile_l0` | `41.92%` | `39.69%` | `[33.56, 40.68]` | `100.00%` | — |
| `repeated_heavy_80pct` | `always_compile` | `74.01%` | `73.63%` | `[59.33, 66.16]` | `97.00%` | — |
| `repeated_heavy_80pct` | `conservative_v2` | `69.84%` | `67.20%` | `[53.62, 59.66]` | `98.80%` | — |
| `repeated_heavy_80pct` | **`bandit_phase3`** | **`75.07%`** | **`73.49%`** | `[61.85, 67.11]` | `98.40%` | `0` |
| `mixed_50pct` | `never_compile_l0` | `28.44%` | `26.24%` | `[20.46, 26.98]` | `100.00%` | — |
| `mixed_50pct` | `always_compile` | `50.30%` | `61.09%` | `[36.13, 45.28]` | `93.60%` | — |
| `mixed_50pct` | `conservative_v2` | `43.43%` | `42.05%` | `[26.50, 33.33]` | `99.20%` | — |
| `mixed_50pct` | **`bandit_phase3`** | **`57.11%`** | **`58.83%`** | `[37.60, 44.18]` | **`99.20%`** | `0` |
| `unfavorable_high_churn_20pct` | `never_compile_l0` | `11.68%` | `11.09%` | `[7.67, 12.63]` | `100.00%` | — |
| `unfavorable_high_churn_20pct` | `always_compile` | **`-39.46%`** | `10.27%` | `[-24.58, -13.17]` | **`77.98%`** | — |
| `unfavorable_high_churn_20pct` | `conservative_v2` | `11.68%` | `11.09%` | `[7.67, 12.63]` | `100.00%` | — |
| `unfavorable_high_churn_20pct` | **`bandit_phase3`** | **`18.03%`** | **`19.84%`** | `[10.10, 15.36]` | **`100.00%`** | `0` |
| `distribution_shift_midpoint` | `never_compile_l0` | `19.08%` | `17.67%` | `[14.41, 20.31]` | `100.00%` | — |
| `distribution_shift_midpoint` | `always_compile` | `32.50%` | `48.72%` | `[13.40, 24.44]` | `86.45%` | — |
| `distribution_shift_midpoint` | `conservative_v2` | `34.02%` | `33.95%` | `[20.20, 26.66]` | `98.24%` | — |
| `distribution_shift_midpoint` | **`bandit_phase3`** | **`45.41%`** | **`49.65%`** | `[29.59, 36.24]` | `96.42%` | **`9`** |

## 5. Suite B5 — Token Proxy Calibration Distortion (`len/4` vs Subword Estimator, M)

| Modality | Bytes / Chars | `len/4` (`approx_tokens`) | Calibrated `subword_proxy` | Ratio (`subword / len4`) | Chars / Subword |
|---|---:|---:|---:|---:|---:|
| `SKILL.md` | `1,218` | `305` | **`398`** | `1.305x` | `3.06` |
| `python_code` (`bandit.py`) | `3,000` | `750` | `1,161` | `1.548x` | `2.58` |
| `compact_pipe` | `81` | `21` | `34` | `1.619x` | `2.38` |
| `dense_json` | `91` | `23` | `40` | **`1.739x`** | `2.27` |
| `verbose_log` | `2,789` | `698` | `1,199` | **`1.718x`** | `2.33` |

`len/4` systematically undercounts symbol-dense JSON, pipe output, and structured logs by `1.62x–1.74x`; `approx_subword_tokens` corrects this distortion without external tokenizer dependencies while staying explicitly labeled as a local proxy.

## 6. Suite B6 — Live Host Session Status (P)

`claude`, `codex`, `gemini`, and `agy` CLI binaries remain absent (`false`) inside the sandbox VM. Gates **G4**, **G7**, and **G8** remain strictly **`PENDING_LIVE_HOST_RUN`** per [`evaluation/LIVE_HOST_EVAL.md`](../evaluation/LIVE_HOST_EVAL.md).
