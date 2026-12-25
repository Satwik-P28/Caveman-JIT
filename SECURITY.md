# Security Policy

## Threat Model Summary

Caveman JIT treats all generated micro-harnesses, external skill files, retrieved documents, repository contents, and tool outputs as **untrusted** until validated.

See [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) for the complete threat model and mitigations.

## Non-Negotiable Security Invariants

1. **OS Kernel Isolation Only (Fail Closed):** Python AST inspection is **not** a security sandbox. Untrusted L3 generated Python code executes only inside OS kernel namespace/mount isolation (`bubblewrap` / `bwrap` with `--unshare-all`, `--die-with-parent`, read-only system mounts, isolated `tmpfs`, scrubbed `env -i`, `RLIMIT_*`, timeout, and output cap). If kernel isolation is unavailable, `SandboxedExecutor` fails closed with `SandboxUnavailableError` and permits only trusted declarative L0/L1/L2 primitives.
2. **Default Deny:** Generated harnesses have no network access, no arbitrary filesystem writes outside scratch, no access to host environment variables or credentials, and no unrestricted subprocess execution.
3. **No Silent Promotion:** Unverified or quarantined harnesses cannot be executed by `cjit run` or auto-selected by the L0-L5 router. Only harnesses in `Active` (or explicit verification mode for `Verified`) run.
4. **Cross-Project Isolation:** Project-private harnesses remain in `<workspace>/.cjit/registry.sqlite`. Only explicitly promoted, path-sanitized, verified capabilities enter `~/.cjit/shared_registry.sqlite`.
5. **Prompt-Injection Quarantine:** External text, docstrings, skill files, and tool outputs are treated as untrusted data and passed through `quarantine_external_text` rather than elevated to privileged instructions.
6. **Zero Paid APIs / Zero Credential Transmission:** The runtime never transmits project data externally and never requires external LLM API keys.

## Reporting a Vulnerability

This is a local release candidate (`v0.1.0`). Do not disclose exploit PoCs publicly before remediation. Document security findings locally in `docs/INDEPENDENT_AUDIT.md` with exact reproduction steps, affected component, and severity.
