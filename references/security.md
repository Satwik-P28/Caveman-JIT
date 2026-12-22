# Threat Model & Sandbox Security

- **Fail-Closed OS Isolation:** Untrusted L3 Python executes only inside `bubblewrap` (`bwrap --unshare-all --die-with-parent --clearenv`, network unreachable, read-only system mounts, isolated `tmpfs`, no host `/home` or token files mounted, POSIX `RLIMIT_CPU`/`RLIMIT_AS`/`RLIMIT_FSIZE`/`RLIMIT_NPROC`, timeout kill, output cap). If unavailable, `SandboxedExecutor` raises `SandboxUnavailableError` — never fall back to bare `exec()`.
- **No AST-as-Sandbox Myth:** Python AST checks assist static analysis only and are not a security boundary.
- **Path & Symlink Safety:** `SafePathResolver` rejects `..` escapes, null bytes, and symlinks resolving outside `<workspace>`.
- **Registry Isolation:** Default scope is `project_private` (`<workspace>/.cjit/registry.sqlite`). Promotion to `~/.cjit/shared_registry.sqlite` rejects hardcoded home paths and detected secret patterns. Imported bundles always enter `Quarantined`.
- **Prompt Injection Defense:** Retrieved text/skills pass through `quarantine_external_text` and are treated strictly as untrusted data.
