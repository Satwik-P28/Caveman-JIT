# Prioritized Future Research Agenda

1. **Live Multi-Host Paid-API Evaluation (Deferred — Requires Authorization & Budget):** Run the frozen `PROTOCOL.md` suite against live Claude Code (Sonnet/Opus) and OpenAI Codex sessions on SkillsBench and SWE-Skills-Bench to replace Tier 2 trace-proxy estimates with direct billed token telemetry.
2. **Cross-Platform Sandbox Backend (`Wasmtime` / WASI):** Add a WebAssembly/WASI backend alongside Linux `bubblewrap` so untrusted L3 generated harnesses also execute with hardware-agnostic capability isolation on macOS and Windows.
3. **Tree-sitter Incremental Parsing:** Integrate MIT-licensed `tree-sitter` grammars as an optional accelerator for exact JS/TS/Rust/Go/C++ AST symbol queries and structural duplicate detection.
4. **Online Contextual Bandit / Anytime-Valid Martingale Oversight:** Extend `oversight.py` beyond stationary Wald SPRT and exchangeable CRC to anytime-valid e-values / non-exchangeable distribution shifts (mirroring 2026 Anytime-Valid Conformal Risk Control research).
5. **Lean 4 Mechanization of Core Proofs:** Mechanize Theorems 1–3 (including the full online ski-rental adversary game and hazard-ceiling stopping rule) in Lean 4 beyond the current SymPy/Z3 checks.
6. **Rust Hot-Path Extraction:** Profile `BoundedExecutionEngine` and `context/filters.py` on multi-hundred-MB logs to determine whether a Rust/PyO3 extension justifies packaging complexity.
