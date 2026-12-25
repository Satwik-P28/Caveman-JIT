# Context Engineering & Caveman Output Protocol

- **Out-of-Context Evidence Store:** SQLite FTS5 (`<workspace>/.cjit/evidence.sqlite`). Large outputs return `ev:<hash12>`. Retrieve selectively via `cjit evidence get ev:<id> --lines A:B` or `cjit evidence search "<query>"`.
- **Deterministic Filtering First:** Strip ANSI codes and boilerplate before returning output. Always preserve exact errors, tracebacks, numbers, math expressions, citations (`arXiv:...`, `DOI`), acceptance criteria, uncertainty flags, and security warnings.
- **Channel Discipline (`CAVEWOMAN`, `arXiv:2606.24083`):** Apply compact formatting strictly to routine machine-to-model status/tool output. **Never** compress task specifications, proofs, or security warnings into broken telegraphic prose.
- **Formatting Policies (`--format`):** `compact`, `json`, `standard`, `mathematical`, `security_critical`, `final_report`. Security warnings and formal proofs automatically override `compact`.
