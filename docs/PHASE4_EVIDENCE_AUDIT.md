# CAVEMAN JIT PHASE IV: FORENSIC EVIDENCE & INTEGRITY AUDIT

**Audit Date:** 2026-12-24  
**Frozen Phase III Baseline:** `v0.3.0-rc` (`dist/caveman-jit-0.3.0-rc.tar.gz`, SHA-256 `812a2d873c57bddbadac0f59b72218ba98f9c08c3d41d3909aafcbf30add2d40`, snapshot frozen at [`evaluation/baseline_phase3/`](../evaluation/baseline_phase3/))  
**Methodology:** Independent extraction and full gate reproduction from the frozen archive, static/dynamic inspection of exception handling across tests, and executable Fail-Before / Pass-After PoC verification against every discovered defect (`R4-01`–`R4-08`).

---

## 1. Phase III Archive Reproduction Results (`v0.3.0-rc`)

Extracted `dist/caveman-jit-0.3.0-rc.tar.gz` into a clean ephemeral directory (verified `sha256sum -c` OK before Phase IV edits) and re-ran all Phase III gates:

| Gate / Check | Frozen Phase III Baseline Outcome | Reproduced Outcome on Extracted `v0.3.0-rc` | Notes / Caveats |
|---|---|---|---|
| **Archive SHA-256 Verification** | `812a2d873c57bddbad...` | **PASS** (`sha256sum -c` exit `0`) | Bit-identical tarball verified before Phase IV changes. |
| **Machine Math Proofs** (`benchmarks/verify_math.py`) | `ALL_THEOREMS_AND_Z3_PROOFS_VERIFIED: OK` | **PASS** (`OK`, SymPy + Z3 exit `0`) | Establishes stated algebraic & finite-slice Z3 properties; see statistical/exchangeability caveats in [`PHASE4_MATHEMATICAL_RESULTS.md`](../research/PHASE4_MATHEMATICAL_RESULTS.md). |
| **Skill Validator** (`install/install.py --validate-skill`) | `{"valid": true, "errors": []}` | **PASS** (`valid: true`, exit `0`) | Validates `agentskills.io` + Codex schema compliance (`1,218` chars / `20` lines). |
| **Test Suite** (`pytest -v`) | `59 passed` | **PASS** (`59 passed`, exit `0`) | Clean isolated test run; forensic audit identified test-hygiene cleanup (`AssertionError` catch patterns) + missing adversarial vectors (`R4-01`–`R4-08`). |
| **Phase III Benchmark** (`benchmarks/phase3_suite.py`) | Frozen metrics in `phase3_results_frozen.json` | **PASS** (`16.166 s`, saved `evaluation/baseline_phase3/phase3_results_reproduced.json`) | Native `rg`/NumPy/SQLite timings matched Tier 1 expectations; B4 routing gains remain fixed-seed `[S]` simulations, not live hosts. |
| **Host CLI Probe** (`codex`, `gemini`, `claude`, `agy`) | Unavailable | **`MISSING` (`PENDING_LIVE_HOST_RUN`)** | `/home/antigravity/.codex`, `.claude`, `.agents` absent; `.gemini` directory present without CLI binary. |

---

## 2. Test-Hygiene & False-Positive Exception Audit (§1)

Audited every `try/except` block across `tests/` (`rg -n "AssertionError" tests/`):
- **Finding (`R4-08b`):** [`tests/test_phase3_security_and_runtime.py`](../tests/test_phase3_security_and_runtime.py) (`5` occurrences) and [`tests/test_phase3_native_and_worker.py`](../tests/test_phase3_native_and_worker.py) (`2` occurrences) relied on manual `try: ...; raise AssertionError(...) except TargetException:` constructs instead of `pytest.raises(...)`. While `AssertionError` was not caught directly because `TargetException` excluded `AssertionError`, manual catch blocks obscured match contracts and violated strict negative-test clarity.
- **Remediation:** Converted all 7 instances cleanly to explicit `with pytest.raises(..., match=...):` assertions; confirmed `0` remaining `try: ... raise AssertionError` patterns across `tests/`.
- **Other Test Quality Checks:** Verified `tests/test_sandbox_security.py` runs genuine `bwrap` subprocess assertions (fail-closed if unavailable), `tests/test_registry_concurrent.py` spawns real 8–24 process SQLite contention pools, and added explicit regression coverage in [`tests/test_phase4_security_audit.py`](../tests/test_phase4_security_audit.py).

---

## 3. Forensic Integrity Findings (`R4-01`–`R4-08`) — Fail-Before & Pass-After Ledger

All 8 issues below were **reproduced first on frozen `v0.3.0-rc`** via standalone PoCs before any source code changes, then patched and verified failing before / passing after in `tests/test_phase4_security_audit.py`:

| ID | Defect Summary | Frozen `v0.3.0-rc` Fail-Before Behavior | Phase IV Fix & Pass-After Test |
|---|---|---|---|
| **R4-01** | **Replay-by-Omission:** `_validate_verification_evidence` checked `bound_hash is not None` and `"evidence_digest" in ev`, allowing callers to omit `program_content_hash`, `artifact_sha256`, and `evidence_digest`. | **Bypassed cleanly:** `shared.transition(..., verification_evidence={"passed": True, "highest_level": "smt_proven", "layers": [...]})` promoted forged harness to `Active smt_proven`. | Structured/`shared` bundles now **forbid omitting** `program_content_hash`, `artifact_sha256` (when code exists), and `evidence_digest` (`test_r4_01_reject_omitted_hash_and_digest_replay`). |
| **R4-02** | **Unkeyed Evidence Digest & Env Spoofing:** `evidence_digest` used plain unkeyed SHA-256 without binding the verifier execution environment; any caller crafting JSON could compute `sha256` without running Z3/PBT. Also unstructured `{"solver": "z3", "passed": True}` worked locally. | **Forged cleanly:** Hand-crafted JSON with self-computed SHA-256 passed `shared.transition(..., "Verified", verification_level="smt_proven")`. | Added per-registry `0o600` HMAC key (`.{stem}.verifier.key` loaded via `O_NOFOLLOW`), mandatory `evidence_hmac` verification in `shared` scope, Python `env_fingerprint` validation, and blocked unstructured `smt_proven` across all scopes (`test_r4_02_*`). |
| **R4-03** | **`promote_to_shared` Capability Laundering & Conditional Sanitization:** (a) Unstructured `project_private` claims (`"smt_proven"` / `"pbt"`) were wrapped as `"promoted_declarative_primitive_evidence"` into `shared`; (b) `_check_shared_sanitization` only ran when `source_workspace_root` was non-`None`. | **Laundered & Leaked:** Fake `smt_proven` in `project_private` became `Active smt_proven` in `shared`; `/home/...` leaked into `shared` whenever `source_workspace_root=None`. | `promote_to_shared` **always** runs sanitization (incl. counterexamples) regardless of `source_workspace_root`, refuses custom `SANDBOX_EXEC`/code without valid project verifier HMAC, and **demotes** unauthenticated declarative claims to live-rechecked `"typed"` signed by `shared.verifier_hmac_key`; `import_bundle` sanitizes before shared registration (`test_r4_03_*`). |
| **R4-04** | **Unauthenticated Local IPC:** `worker_daemon.py` verified UID (`SO_PEERCRED`) but accepted any request without a per-workspace secret auth token and lacked explicit socket dir ownership verification. | **Authenticated-by-UID only:** Raw socket `{"cmd": "ping"}` succeeded without a secret token. | Worker generates `secrets.token_hex(32)` stored with `O_NOFOLLOW` + `0o600` in `.cjit/worker.meta.json`, checks `0o700` dir ownership, and requires `hmac.compare_digest` token match per request (`test_r4_04_*`). |
| **R4-05** | **Incomplete `FS_READ` Fingerprint Args & Missing Runtime Version:** `_fast_workspace_stat_fp` checked only `file_path`/`file`/`target_file`, missing `path`, `paths`, `target` (used by `swe.config_validate`, `swe.symbol_extract`, `res.citation_validate`), and omitted Python version. | **Triggered full walk or risked stale args:** Single-file `path`/`paths` edits risked stale handling under read-only/fast paths; cross-Python cache collisions unguarded. | Expanded `_SINGLE_FILE_ARG_KEYS` + `paths` statting cleanly with `follow_symlinks=True` and prefixed `cache_key` with `sys.version.split()[0]` (`test_r4_05_*`). |
| **R4-06** | **`ContentAddressedNodeCache` Output Aliasing:** `get()` and `put()` stored direct object references; callers mutating returned `dict`/`list` corrupted cached entries for future invocations. | **Corrupted Cache:** Mutating `r1["outputs"]["y"]["file_count"] = -999` altered `r2` output identically. | Enforced `copy.deepcopy` on `get()` and `put()` (`test_r4_06_node_cache_prevents_mutable_output_aliasing`). |
| **R4-07** | **Unbounded `param_sweep` `max_points` DoS:** Callers passing `max_points=10**9` could bypass the default `10_000` ceiling and cause NumPy/product memory exhaustion. | **Accepts `10**9` ceiling:** Only limited by available RAM. | Added strict `HARD_MAX_SWEEP_POINTS = 1_000_000` validation (`test_r4_07_*`). |
| **R4-08** | **Stat-Then-Open TOCTOU & Symlink Follow Risks:** `swe.py` and `research_ops.py` used `.read_text()`/`.stat()` without `O_NOFOLLOW` + chunk size cap; `install.py` used `.exists()` before removal. | **Vulnerable to intra-step symlink race** inside untrusted workspaces. | Added `O_NOFOLLOW` + `fstat` regular-file + incremental byte-limit readers in `swe.py`/`research_ops.py`/`scripts/cjit` (`8MB`), and `os.lstat` checks in `install.py` (`test_r4_08_*`). |
