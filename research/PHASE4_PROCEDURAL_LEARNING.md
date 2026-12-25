# CAVEMAN JIT PHASE IV: FULL-LIFECYCLE ECONOMICS & PROCEDURAL LEARNING RESULTS

**Benchmark Script:** [`benchmarks/phase4_lifecycle_and_learning.py`](../benchmarks/phase4_lifecycle_and_learning.py)  
**Raw Frozen Artifacts:** [`benchmarks/results/phase4_results.json`](../benchmarks/results/phase4_results.json) (Host: Linux, Python `3.12.3`, 4 vCPUs, PRNG Seed `2026122404`)  
**Epistemic Tags:** `[M]` Direct OS/SQLite/CPU/RSS benchmark measurement; `[S]` Deterministic workspace execution paired with calibrated token-cost accounting model (`C_PLAN`, `TOOL_CALL_IO`, `SKILL_PROMPT_OVERHEAD=398`).

---

## 1. Separated Full-Lifecycle Execution Economics (§2)

To eliminate denominator conflation (e.g., citing tight in-process loops as full agent task throughput), all **10 lifecycle stages** were benchmarked on real objects inside a 25-file git workspace (`repo_alpha`):

### 1.1 Stage-by-Stage Latency & Resource Profile (`[M]`)

| Stage | Operation | Samples ($n$) | Mean (ms) | $p_{50}$ (ms) | $p_{95}$ (ms) | $p_{99}$ (ms) |
|---|---|---:|---:|---:|---:|---:|
| **1. Identify / Route** | `route_task` adaptive decision | 200 | `0.0053` | `0.0047` | `0.0072` | `0.0132` |
| **2. Compile (DAG Assembly)** | `compile_composition` (no LLM wait) | 100 | `0.1151` | `0.0935` | `0.1964` | `0.4318` |
| **3. Static Verify** | `V0` syntax + `V1` CJIR type/effect/budget check | 100 | `0.0566` | `0.0496` | `0.0903` | `0.1174` |
| **4a. Dynamic Verify (`V0`–`V3`)** | Contract + 25 PBT cases + HMAC signing | 40 | `0.4370` | `0.4138` | `0.5690` | `0.7009` |
| **4b. Full Verify (`V0`–`V4` + Z3)** | Adds real Z3 linear integer SMT proof + HMAC | 30 | `17.5906` | `13.6604` | `19.0310` | `124.0828` |
| **5. Registry Activation** | SQLite WAL `register -> Tested -> Verified -> Active` | 50 | `71.8829` | `70.6934` | `78.1206` | `84.0844` |
| **6. Retrieval (`M=50`)** | `search(..., active_only=True)[:5]` + `get()` | 100 | `5.5365` | `5.0410` | `5.9198` | `22.1188` |
| **7a. Cold DAG Execution** | `BoundedExecutionEngine.execute_cjir` (uncached 25-file audit) | 30 | `9.6719` | `9.2166` | `12.1689` | `17.3641` |
| **7b. Warm Guarded Execution** | `execute_cjir` with warm `ContentAddressedNodeCache` | 200 | `1.9150` | `1.7695` | `2.6408` | `3.6959` |
| **7c. Direct Native Python Baseline** | Plain `swe.repo_inventory` + `swe.symbol_extract` calls | 30 | `7.3401` | `7.2493` | `8.0226` | `8.7249` |
| **8. Live Dependency Check** | `collect_live_dependencies` (`file:`, `pkg:`, `git_head`) + guards | 100 | `1.3196` | `1.1241` | `1.3612` | `3.1576` |
| **9. Invalidation** | `invalidate_by_dependency` SQLite WAL commit | 30 | `1.4693` | `0.5528` | `0.8306` | `27.3337` |
| **10. CEGAR Repair + Re-Verify** | `bounded_cegar_repair` (1 patch) + layered re-verify | 25 | `0.6575` | `0.6042` | `0.8652` | `1.1149` |

**Memory Footprint (`[M]`):** Peak RSS `35,488 KB -> 76,128 KB` (`+40,640 KB` net across full 10-stage load incl. Z3 + NumPy initialization).

### 1.2 Explicitly Separated Throughput Denominators (`[M]`)

| Metric Denominator | Measured Value | Meaning & Critical Honesty Constraint |
|---|---:|---|
| **Primitive ops / sec (`L0`)** | **163,303.3 ops/s** | In-process `sci.exact_stats` over 5 scalars; zero SQLite/IPC/LLM. |
| **Existing harnesses / sec (Cold DAG)** | **103.39 /s** | Cold 25-file 2-node DAG (`9.67 ms` mean). |
| **Existing harnesses / sec (Warm LRU DAG)** | **522.18 /s** | Warm cached node outputs with live stat validation (`1.92 ms` mean). |
| **New DAG syntheses / min (Deterministic)** | **521,179.5 /min** | Measures typed AST composition assembly (`0.115 ms`), **NOT** frontier LLM generation seconds. |
| **Verified activations / min (SQLite + HMAC)** | **834.7 /min** | Bounded by durable SQLite WAL fsync/transaction commits (`71.88 ms` mean). |
| **Completed tasks / min (Cold, no SMT)** | **730.7 /min** | Full route + compose + V0–V3 verify + register + cold execute (`~82.1 ms`). |
| **Completed tasks / min (Cold, with Z3 SMT)** | **604.4 /min** | Same lifecycle including Z3 linear solver (`~99.3 ms`). |
| **Completed tasks / min (Warm Guarded Reuse)** | **6,836.5 /min** | Route + `M=50` search + live guard check + warm DAG execute (`~8.78 ms`). |
| **Warm CJIT vs Direct Native Python Ratio** | **0.84×** (`7.34 ms / 8.78 ms`) | **Honest Overhead Finding:** On tiny <10 ms Python workloads, SQLite retrieval (`5.54 ms`) + dep check (`1.32 ms`) makes warm CJIT **19% slower in wall clock** than direct uncached calls! Cold harness execution is **1.32× slower** (`9.67 ms` vs `7.34 ms`). Value comes from eliminating multi-turn LLM reasoning & large context loads, NOT raw Python wall-clock acceleration. |

---

## 2. Registry Scaling & Interference Curve ($M = 10 \to 500$, `[M]`)

Because `CapabilityRegistry.search()` currently executes `SELECT * FROM harnesses WHERE state = 'Active' ORDER BY updated_at DESC` and deserializes JSON rows in Python, expanding active cardinality $M$ with newer lexical distractors (`audit_helper_...`) yields:

| Active Harnesses ($M$) | Specific Search `"audit config"` $p_{50}$ (ms) | Broad Search `"audit"` $p_{50}$ (ms) | Specific $p_{95}$ (ms) | False Candidates Scanned | Recency Top-5 Recall (Broad Query) |
|---:|---:|---:|---:|---:|---:|
| **10** | `1.1858` | `1.2040` | `1.3547` | `9` | **`0.000`** |
| **50** | `3.6057` | `3.4833` | `4.4349` | `49` | **`0.000`** |
| **200** | `12.9089` | `12.3446` | `30.1084` | `199` | **`0.000`** |
| **500** | `33.2458` | `32.4035` | `56.2003` | `499` | **`0.000`** |

**Confirmed Bottleneck (Grounds Theorem 4.2):**
1. Retrieval latency scales almost strictly linearly ($\sim 0.066\text{ ms/harness}$, `+28×` from $M=10$ to $M=500$).
2. Under recency ordering (`updated_at DESC`), even `9` newer distractors sharing a stem (`"audit"`) push the target harness out of the top-5 window (`recall = 0.000`). Specific multi-token queries or exact `harness_id` lookups prevent target drowning, confirming why library pruning + FTS/exact indexing are mathematically essential for lifelong learning.

---

## 3. Sequential Procedural Learning & Negative-Transfer Study ($N = 80$, `[M]` Execution + `[S]` Token Model)

Evaluated **6 memory regimes** across **80 real workspace tasks** spanning 5 task families (`swe_audit`, `config_schema`, `citation_ledger`, `scientific_sweep`, `ast_security_scan`):
- **Phase A (Tasks 1–40):** Seen repository `repo_alpha`.
- **Phase B (Tasks 41–60):** Unseen held-out repository `repo_beta` (testing parameterized cross-repo transfer vs output memorization).
- **Phase C (Tasks 61–80):** **Dependency Drift + Registry Bloat Shock** (`app_config.json` migrates `v1 -> v2`, unsafe `eval()` injected into `pkg_alpha/mod_00.py`, `120` distractor harnesses added).

### 3.1 Overall & Phase-Separated Performance

| Memory Regime | Overall Acc (%) | Phase A Acc / Reuse | Phase B Unseen Acc / Reuse | Phase C Drift Acc / Reuse | Stale Error Rate (%) | Mean Wall (ms) | Sim Tokens / Correct (`[S]`) |
|---|---:|---|---|---|---:|---:|---:|
| **`M0_no_memory`** | `100.0` | `100.0%` / `0%` | `100.0%` / `0%` | `100.0%` / `0%` | `0.0` | `2.029` | `1,860.0` |
| **`M1_textual_memory`** (`EvidenceStore`) | `100.0` | `100.0%` / `0%` | `100.0%` / `0%` | `100.0%` / `0%` | `0.0` | `5.998` | `1,800.47` |
| **`M2_output_cache`** (`NodeCache`) | `100.0` | `100.0%` / `87.5%` | `100.0%` / `75.0%` *(50% bin 41–50)* | `100.0%` / `50.0%` *(0% bin 61–70)* | `0.0` | `0.675` | `600.0` |
| **`M3_fixed_skills`** (`L0` static) | `100.0` | `100.0%` / `0%` | `100.0%` / `0%` | `100.0%` / `0%` | `0.0` | `1.974` | `1,261.78` |
| **`M4_unguarded_proc_memory`** | **`92.5`** | `100.0%` / `87.5%` | `100.0%` / `100.0%` | **`70.0%`** / `100.0%` | **`7.5`** (`30%` Ph C) | `1.889` | `315.51` |
| **`M5_cjit_verified_adaptive`** | **`100.0`** | `100.0%` / `87.5%` | `100.0%` / **`90.0%`** | **`100.0%`** / `80.0%` | **`0.0`** | **`14.488`** *(25.4 in Ph C)* | **`369.73`** (`-80.12%` vs M0) |

### 3.2 Statistical Summary & Core Findings
- **Break-Even & Savings (`M5` vs `M0`, `[S]`):** `M5` saves **`1,490.28` calibrated tokens/task** (95% paired bootstrap CI: **`[1,322.58, 1,641.53]`**, **`-80.12%`** total) with **cumulative break-even crossover at Task 6**, while preserving **`100.0%` verified accuracy** (`diff = 0.0`, CI `[0.0, 0.0]`).
- **Genuine Unseen-Repo Transfer (`B_unseen_beta`):** `M5` transfers workspace-parameterized DAG harnesses immediately to `repo_beta` (**`90.0%` reuse**, `298.0` sim tokens/task vs `600.0` for exact output memoization `M2`, which misses every single family on first unseen visit).
- **Guard-Protected Negative Transfer Avoidance (`M5` vs `M4`):** Unguarded procedural reuse (`M4`) blindly replays frozen schema/security assumptions after Phase C drift, causing **`30.0%` Phase-C error rate** (`7.5%` overall accuracy drop; `M5 - M4 = +7.5 pp`, CI **`[+2.5 pp, +13.75 pp]`**). `M5` detects stale file hashes via `collect_live_dependencies`, triggers `Active -> Invalidated`, recompiles with updated guards, and retains **`100.0%` verified correctness**.
- **Registry Bloat Latency Cost (`M5` Phase C):** Injecting `120` distractor harnesses into `M5` drove mean task latency from **`10.95 ms` (Phase B) -> `25.40 ms` (Phase C)** due to SQLite JSON search scanning + guard invalidation re-verification — confirming in real code why registry capacity pruning and FTS/indexed filtering are needed next.
