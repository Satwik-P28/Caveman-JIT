# Phase II Experimental Results — Skill Overhead, Competitive Baselines & Conservative Routing

> **Scope & Epistemic Notice:**
> All measurements below were executed directly on this Linux VM (`Ubuntu 24.04`, `Linux 6.18.65`, `Python 3.12.3` `/usr/bin/python3` & `3.12.16` `/opt/pyenv/shims/python3`, `bubblewrap 0.9.0`, `Z3 4.8.12`, `NumPy 1.26.4`). **No live `claude` or `codex` CLI binary exists in this environment**, so live host Gates **G4**, **G7**, and **G8** remain explicitly `PENDING_LIVE_HOST_RUN`. Baseline commit `ec25882` evidence ([`benchmarks/results/latest.json`](../benchmarks/results/latest.json)) is preserved untouched; raw reproduction logs sit in [`evaluation/baseline_ec25882/`](../evaluation/baseline_ec25882/).

---

## 1. Reproduced Baseline Gates on Clean `ec25882` Export (`evaluation/reproduce_gates.sh`)

Using `git archive ec25882` into an isolated temp directory:

| Gate | Command | Exit Code | Wall Time | Result |
|---|---|---:|---:|---|
| `G1_verify_math` | `/usr/bin/python3 benchmarks/verify_math.py` | `0` | `2,813 ms` | `ALL_THEOREMS_AND_Z3_PROOFS_VERIFIED: OK` |
| `G2_pytest` | `PYTHONPATH=src /usr/bin/python3 -m pytest -q` | `0` | `4,509 ms` | `41 passed, 1 warning in 3.99s` |
| `G3_validate_skill` | `/usr/bin/python3 install/install.py --validate-skill` | `0` | `95 ms` | `{"valid": true, "errors": []}` |
| `G4_cross_host_smoke` | Temp-HOME install → `compile` (`claude-code`) → `verify` → `run` (`codex`) → `invalidate` → `--uninstall` + `end_to_end_demo.py` | `0` | `3,601 ms` | `GATE_4_E2E_OK` (registry smoke, NOT native CLI) |
| `G5_benchmarks` | `/usr/bin/python3 benchmarks/run_all.py --verify-reproducibility` | `0` | `14,996 ms` | `cjit.benchmark.v2` (`-67.75%` proxy, `4/4` preserved) |

---

## 2. Skill Activation Overhead & Unified `cjit exec` Turn Reduction

Measured in [`evaluation/skill_audit_baseline.json`](../evaluation/skill_audit_baseline.json) and [`benchmarks/results/phase2_baselines.json`](../benchmarks/results/phase2_baselines.json):

| Metric | `ec25882` (`v0.1.0`) | Phase II (`v0.2.0-rc`) | Delta |
|---|---:|---:|---:|
| [`SKILL.md`](../SKILL.md) total size | `61` lines / `4,275` chars / `1,069` `tokens_proxy` | `482` `tokens_proxy` | **`-54.91%`** |
| Skill `description` catalog cost | `443` chars / `111` `tokens_proxy` | `55` `tokens_proxy` | **`-50.45%`** |
| Workflow invocation (4 repo ops) | `4` spawns (`find`→`route`→`run`→`stats`): `2,224.70 ms`, `150` `tokens_proxy` | `1` spawn (`cjit exec`): `1,127.79 ms`, `94` `tokens_proxy` | **`1.97x` faster wall**, **`-37.33%` stdout tokens** |
| Single `cjit exec swe.repo_inventory` (`pyenv` shim vs `/usr/bin/python3`) | — | `538.43 ms` (`pyenv`) vs `218.77 ms` (`/usr/bin/python3`, 5-run median) | `/opt/pyenv/shims/python3` adds **`+319.66 ms` (`2.46x`)** |

---

## 3. Competitive Computational Baselines (`benchmarks/phase2_baselines.py`)

Where Phase I compared `sci.param_sweep` only against per-task subprocess spawning (`4,517.6x`), Phase II compares Caveman JIT directly against idiomatic local Python and CLI tools (**honestly reporting every slowdown**):

### 3.1 Numeric Parameter Sweep Scaling (`1.0*x + 2.0*y` grid)

| Scale ($N$) | `numpy` Vectorized (ms) | Python Loop (ms) | List Comp (ms) | Compiled `map` (ms) | `ThreadPool` (ms) | `Multiprocess` (ms) | `cjit sci.param_sweep` (ms) | `cjit` Per-Task Engine (ms) | Slowdown vs ListComp / NumPy |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| `100` | `0.0859` | `0.0077` | `0.0057` | `0.0119` | `4.185` | — | `1.046` | `3.184` | `182.8x` / `12.2x` |
| `1,000` | `0.0411` | `0.0893` | `0.0697` | `0.1221` | `19.770` | — | `10.055` | `34.745` | `144.3x` / `244.7x` |
| `10,000` | `0.2545` | `0.9932` | `0.7011` | `1.3433` | `189.403` | `28.246` | `83.270` | `353.974` | `118.8x` / `327.2x` |
| `100,000` | `2.5987` | `11.0772` | `11.7919` | `15.9252` | — | — | `754.369` | `3,475.435` | **`64.0x`** / **`290.3x`** |

- Single CLI invocation `cjit exec sci.param_sweep` adds `521.13 ms` (incl. `pyenv` startup) and emits `34` compact `tokens_proxy`.
- **Verdict:** Whenever native NumPy or pure compiled Python applies locally inside an existing script, `sci.param_sweep` is **64x–327x slower** in raw compute because safe AST interpretation and per-point checks carry Python overhead. Its purpose is zero-eval untrusted safe parameter exploration with evidence offloaded to `.cjit/evidence.sqlite`.

### 3.2 Repository Search & Async I/O Baselines

| Task | Native Tool / Idiomatic Python | `cjit` Unified Path | Comparison |
|---|---|---|---|
| Repo definition search (`283` hits) | `rg`: **`13.23 ms`**, `6,283` stdout `tokens_proxy` (`283` lines); pure Python walk: **`8.97 ms`** | `cjit exec swe.structured_search`: `572.85 ms`, **`33` `tokens_proxy`** (`ev:...` pointer) | `rg` is **`43.3x` faster** in wall time; `cjit` puts **`190.4x` fewer tokens** directly into model context |
| `200` concurrent file reads | `asyncio.gather`: **`10.389 ms`**; `ThreadPoolExecutor`: `77.656 ms` | `cjit` coalesced batch: `237.995 ms` (uncoalesced: `269.529 ms`) | `asyncio` is **`22.9x` faster** in-process |

---

## 4. Mechanism Marginal Utility & Five-Policy Routing Evaluation

1. **Individual Mechanism Ablations (`phase2_baselines.json`):**
   - Slimmed `SKILL.md`: `1,069` → `482` `tokens_proxy` (**`-54.91%`**).
   - `swe.symbol_extract` vs raw Python source: **`-86.83%`** tokens.
   - `protocol.py` compact vs standard format: **`-98.41%`** tokens.
   - Deterministic log filter: **`-93.13%`** bytes with **100% critical signal preservation** (`filter_signals_preserved=true`).
2. **Five-Policy Conservative Routing Benchmark (`n = 140` workloads, seed `20261223`, skill tax `482` `tokens_proxy`):**

| Policy | `recurring_stable` | `high_churn_shift` | `high_verify_cost` | `trivial_edit` | `one_off_novel` | `security_ambiguous` | `uncertain_applicability` | **Total Tokens** | **Safety %** |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **`conservative_v2`** | `65,360` | `263,096` | `134,560` | **`5,373`** | `40,920` | `187,258` | `193,610` | **`890,177`** | **100.0%** |
| `baseline_adaptive_v1` | `65,360` | `263,096` | `188,385` | `15,013` | `40,920` | `187,258` | `191,408` | `951,440` | 100.0% |
| `always_compile` | `113,679` | `364,233` | `188,385` | `42,381` | `67,575` | `95,481` | `191,408` | `1,063,142` | **85.7%** |
| `fixed_threshold_n3` | `113,679` | `364,233` | `188,385` | `15,013` | `40,920` | `187,258` | `191,408` | `1,100,896` | 100.0% |
| `never_compile` | `565,480` | `253,456` | `124,920` | `5,373` | `31,280` | `177,618` | `183,970` | `1,342,097` | 100.0% |
