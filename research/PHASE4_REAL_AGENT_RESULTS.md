# CAVEMAN JIT PHASE IV: LIVE-HOST VALIDATION & PRODUCT QUALIFICATION

**Status:** **`PENDING_LIVE_HOST_RUN`** (`G4`, `G7`, `G8` remain strictly unexecuted locally because `codex`, `gemini`, `claude`, and `agy` binaries do not exist in the isolated sandbox VM).  
**Portable Evaluation Package:** [`evaluation/live_host_kit/`](../evaluation/live_host_kit/README.md) (verified by [`tests/test_phase4_eval_kit.py`](../tests/test_phase4_eval_kit.py)).

---

## 1. Local Environment Host Probe (`[M]`)

Checked directly prior to Phase IV reporting (`benchmarks/phase4_lifecycle_and_learning.py`):
- `codex` CLI (`PATH`): **MISSING** (`available: false`, `~/.codex` absent)
- `gemini` CLI (`PATH`): **MISSING** (`available: false`, `~/.gemini` dir exists without binary)
- `claude` CLI (`PATH`): **MISSING** (`available: false`, `~/.claude` absent)
- `agy` CLI (`PATH`): **MISSING** (`available: false`)

Consistent with Phase IV Governance §0 and §3, **zero live-host effectiveness claims are extrapolated from simulated host labels or mocks.**

---

## 2. Product Qualification & Usability Metrics (`[M]`)

Evaluated developer/researcher onboarding friction without internal source knowledge:

| Qualification Dimension | Measured Outcome | Evidence & Target Details |
|---|---|---|
| **Skill Specification Validity** | **PASS (`0` errors)** | `python3 install/install.py --validate-skill` (`agentskills.io` + OpenAI Codex `quick_validate.py`). |
| **Mandatory Context Load (`SKILL.md`)** | **`20` lines / `1,218` chars** | `305` `len/4` proxy / `398` subword proxy (target $\le 500$ tokens met cleanly). Progressive references split across 6 files under `references/`. |
| **Install Latency & Scope Isolation** | **`< 2.5 s` (`0` errors)** | Tested in `tests/test_phase4_eval_kit.py`: single command `--target codex --scope project --project <dir> --mode symlink` places `<proj>/.agents/skills/caveman-jit/SKILL.md`. Supports `--target gemini` & `--target claude`. |
| **Uninstallation Completeness** | **`0` leftover artifacts** | Verified manifest-scoped `--uninstall` removes exact installed skill directory/shim cleanly without touching unrelated files. |
| **Unified Execution Friction (`cjit exec`)** | **1 CLI call (`83.99 ms` worker)** | Replaces 4 separate CLI turns (`route`, `compile`, `verify`, `run`) with one unified command; exact `ev:<hash12>` offload references. |
| **Trivial-Task Bypass Enforcement** | **Deterministic `BYPASS`** | `SKILL.md` rule 1 + `route_task` (`policy_mode="conservative"`) bypasses runtime for `< 600` token one-off / trivial edits (`T6_trivial_single_turn_edit` automated verifier checks `.cjit/ledger.jsonl` stays uncreated/empty). |
| **Failure Recovery / Fail-Closed UX** | **Clear JSON/Compact status** | Missing `auth_token`, drifted dep guards (`Invalidated` + reason), symlink rejections (`O_NOFOLLOW`), and missing live CLIs (`exit 3`) surface structured non-silent errors. |
| **Cross-Platform Sandbox Caveat** | **Linux `bwrap` only (`fails closed`)** | macOS/Windows or nested containers lacking user namespaces fail closed for untrusted `SANDBOX_EXEC` while allowing `L0`–`L2` declarative pipelines. |

---

## 3. Turnkey Live-Host Evaluation Package (`evaluation/live_host_kit/`)

Everything required for a local developer/researcher with Codex, Gemini, or Claude subscriptions to close **G4**, **G7**, and **G8** is frozen and pre-tested:
- **Fixtures (`evaluation/live_host_kit/fixtures/tasks.json`):** 5 configurations (`A_vanilla`, `B_concise_only`, `C_native_tools`, `D_phase2_cjit`, `E_phase4_cjit`) across 7 held-out tasks (`T1` repo investigation, `T2` regression debugging, `T3` Z3 SMT proof/counterexample, `T4` 10,000-point NumPy parameter sweep, `T5` literature CSV audit, `T6` trivial 1-line edit bypass control, `T7` Codex ↔ Gemini/Claude cross-session transfer & dependency invalidation).
- **Telemetry & Scoring (`score_results.py`):** Extracts `uncached_input_tokens`, `cached_input_tokens`, `output_tokens`, `thought_or_reasoning_tokens`, and `model_calls` directly from **Gemini CLI JSON (`stats.models`)**, **Codex rollout JSONL (`usage`)**, and **Claude `stream-json`**, evaluating `tokens_per_correct_task` under both flat and KV-weighted costs (`0.10*cached + 1.0*uncached + 5.0*output`) with Holm-Bonferroni correction and 5,000-resample paired bootstrap CIs (`-2.0%` non-inferiority margin).
- **Privacy Exporter (`export_redacted.py`):** Fail-closed redaction of API secrets, `/home/<user>`, `/Users/<user>`, workspace paths, and email addresses prior to publishing benchmark results.
- **Automated Runner (`run_live_eval.sh`):** Exits cleanly with status `3` (`PENDING_LIVE_HOST_RUN`) whenever a host CLI is missing, otherwise installs, runs fixtures in isolated `/tmp`, verifies deterministic outcomes, scores/redacts, and cleanly uninstalls.

---

## 4. Exact Unexecuted Verification Matrix (G4 / G7 / G8)

| Matrix Axis | Condition | Status |
|---|---|---|
| **Codex CLI (`codex exec --json`) `A`–`E` × `T1`–`T7`** | Live model subscription run on user host | **`PENDING_LIVE_HOST_RUN`** |
| **Gemini CLI (`gemini -p --output-format json`) `A`–`E` × `T1`–`T7`** | Live model subscription run on user host | **`PENDING_LIVE_HOST_RUN`** |
| **Claude Code (`claude -p --output-format stream-json`) `A`–`E` × `T1`–`T7`** | Live model subscription run on user host | **`PENDING_LIVE_HOST_RUN`** |
| **Cross-Model Transfer (`codex -> gemini/claude -> dep drift` & reverse)** | Live host sessions sharing `CJIT_HOME` SQLite | **`PENDING_LIVE_HOST_RUN`** |
| **Offline Kit Verifiers (`extract_token_usage`, `verify_task_outcome`, PII scrub, install/uninstall)** | Automated unit/integration check | **PASS (`3/3` in `tests/test_phase4_eval_kit.py`)** |
