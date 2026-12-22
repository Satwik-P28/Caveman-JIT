"""Persistent content-addressed SQLite capability registry with strict lifecycle gates."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

from ..ir.nodes import CJIRProgram
from ..ir.serializer import canonical_json, compute_content_hash, serialize_program

LIFECYCLE_STATES = (
    "Proposed",
    "Generated",
    "Tested",
    "Verified",
    "Active",
    "Quarantined",
    "Deprecated",
    "Invalidated",
)

VALID_VERIFICATION_LEVELS = frozenset(
    {"unverified", "syntactic", "typed", "contract", "pbt", "smt_proven"}
)
PROMOTABLE_VERIFICATION_LEVELS = frozenset({"typed", "contract", "pbt", "smt_proven"})

ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "Proposed": frozenset({"Generated", "Quarantined", "Deprecated"}),
    "Generated": frozenset({"Tested", "Quarantined", "Deprecated"}),
    "Tested": frozenset({"Verified", "Quarantined", "Invalidated", "Deprecated"}),
    "Verified": frozenset({"Active", "Quarantined", "Invalidated", "Deprecated"}),
    "Active": frozenset({"Quarantined", "Deprecated", "Invalidated"}),
    "Quarantined": frozenset({"Tested", "Deprecated", "Invalidated"}),
    "Deprecated": frozenset(),
    "Invalidated": frozenset({"Proposed", "Generated", "Tested", "Deprecated"}),
}

_SECRET_PAT = re.compile(
    r"("
    r"sk-[A-Za-z0-9_-]{16,}"
    r"|github_pat_[A-Za-z0-9_]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|glpat-[A-Za-z0-9_-]{16,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|xox[baprs]-[A-Za-z0-9-]{16,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|Bearer\s+[A-Za-z0-9._-]{16,}"
    r"|/opt/antigravity/tokens"
    r")",
    re.I,
)

_PRIVATE_PATH_PAT = re.compile(
    r"(/(?:home|Users)/[A-Za-z0-9_.-]+/|/root/|(?i:[A-Z]:\\Users\\))"
)


def default_project_registry_path(workspace_root: Path | str) -> Path:
    return Path(workspace_root).resolve() / ".cjit" / "registry.sqlite"


def default_shared_registry_path() -> Path:
    cjit_home = Path(os.environ.get("CJIT_HOME", Path.home() / ".cjit"))
    return cjit_home / "shared_registry.sqlite"


class RegistryTransitionError(ValueError):
    """Raised on illegal lifecycle transition or unverified promotion."""


class CapabilityRegistry:
    """Transactional WAL SQLite registry supporting concurrent Claude Code & Codex access."""

    def __init__(self, db_path: Path | str, scope: str = "project_private") -> None:
        if scope not in {"project_private", "shared"}:
            raise ValueError(f"Invalid scope: {scope!r}")
        self.db_path = Path(db_path)
        self.scope = scope
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def _init_schema(self) -> None:
        with self._connect() as con:
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS harnesses (
                    harness_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    version TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    scope TEXT NOT NULL,
                    state TEXT NOT NULL,
                    cjir_json TEXT NOT NULL,
                    artifact_code TEXT,
                    input_contract_json TEXT NOT NULL,
                    output_contract_json TEXT NOT NULL,
                    guards_json TEXT NOT NULL,
                    dependencies_json TEXT NOT NULL,
                    origin_model TEXT NOT NULL,
                    origin_adapter TEXT NOT NULL,
                    verification_level TEXT NOT NULL,
                    verification_evidence_json TEXT NOT NULL,
                    known_limitations_json TEXT NOT NULL,
                    parent_version_id TEXT,
                    runs INTEGER NOT NULL DEFAULT 0,
                    successes INTEGER NOT NULL DEFAULT 0,
                    guard_failures INTEGER NOT NULL DEFAULT 0,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    total_cpu_ms REAL NOT NULL DEFAULT 0.0,
                    tokens_saved_est REAL NOT NULL DEFAULT 0.0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            con.execute("CREATE INDEX IF NOT EXISTS idx_harnesses_hash ON harnesses(content_hash)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_harnesses_state ON harnesses(state)")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS counterexamples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    harness_id TEXT NOT NULL,
                    input_json TEXT NOT NULL,
                    failure_class TEXT NOT NULL,
                    detail TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    FOREIGN KEY(harness_id) REFERENCES harnesses(harness_id)
                )
                """
            )
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    harness_id TEXT NOT NULL,
                    event TEXT NOT NULL,
                    from_state TEXT,
                    to_state TEXT,
                    detail_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )

    def _record_history(
        self,
        con: sqlite3.Connection,
        harness_id: str,
        event: str,
        from_state: str | None,
        to_state: str | None,
        detail: dict[str, Any],
    ) -> None:
        con.execute(
            "INSERT INTO history (harness_id, event, from_state, to_state, detail_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (harness_id, event, from_state, to_state, canonical_json(detail), time.time()),
        )

    def _check_shared_sanitization(self, *texts: str | None) -> None:
        combined = "\n".join(t for t in texts if t)
        if _SECRET_PAT.search(combined):
            raise RegistryTransitionError(
                "Refusing shared-registry write: possible secret or token pattern detected"
            )
        if _PRIVATE_PATH_PAT.search(combined):
            raise RegistryTransitionError(
                "Refusing shared-registry write: private home/user path detected; parameterize before sharing"
            )

    def register_harness(
        self,
        program: CJIRProgram,
        *,
        artifact_code: str | None = None,
        dependencies: dict[str, str] | None = None,
        origin_model: str = "unknown",
        origin_adapter: str = "cli",
        known_limitations: list[str] | None = None,
        parent_version_id: str | None = None,
        initial_state: str = "Proposed",
    ) -> str:
        if initial_state not in {"Proposed", "Generated"}:
            raise RegistryTransitionError(
                f"Cannot register new harness directly in state {initial_state!r}; must start Proposed/Generated"
            )
        cjir_json = serialize_program(program)
        content_hash = compute_content_hash(program)
        now = time.time()
        in_contract = {k: v.to_dict() for k, v in program.inputs.items()}
        out_contract = dict(program.outputs)
        guards_json = canonical_json([g.to_dict() for g in program.applicability_guards])
        deps_json = canonical_json(dependencies or {})
        lim_json = canonical_json(known_limitations or [])

        if self.scope == "shared":
            self._check_shared_sanitization(
                cjir_json, artifact_code, deps_json, lim_json, origin_model, origin_adapter
            )

        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            existing = con.execute(
                "SELECT harness_id FROM harnesses WHERE harness_id = ?", (program.program_id,)
            ).fetchone()
            if existing is not None:
                con.execute("ROLLBACK")
                raise RegistryTransitionError(f"Harness ID {program.program_id!r} already exists")
            con.execute(
                """
                INSERT INTO harnesses (
                    harness_id, name, version, content_hash, scope, state, cjir_json,
                    artifact_code, input_contract_json, output_contract_json, guards_json,
                    dependencies_json, origin_model, origin_adapter, verification_level,
                    verification_evidence_json, known_limitations_json, parent_version_id,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    program.program_id,
                    program.name,
                    program.version,
                    content_hash,
                    self.scope,
                    initial_state,
                    cjir_json,
                    artifact_code,
                    canonical_json(in_contract),
                    canonical_json(out_contract),
                    guards_json,
                    deps_json,
                    origin_model,
                    origin_adapter,
                    "unverified",
                    "{}",
                    lim_json,
                    parent_version_id,
                    now,
                    now,
                ),
            )
            self._record_history(
                con,
                program.program_id,
                "register",
                None,
                initial_state,
                {"content_hash": content_hash, "adapter": origin_adapter, "model": origin_model},
            )
            con.execute("COMMIT")
            return program.program_id
        except Exception:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def transition(
        self,
        harness_id: str,
        to_state: str,
        *,
        verification_level: str | None = None,
        verification_evidence: dict[str, Any] | None = None,
        reason: str = "",
    ) -> None:
        if to_state not in LIFECYCLE_STATES:
            raise RegistryTransitionError(f"Unknown lifecycle state: {to_state!r}")
        if verification_level is not None and verification_level not in VALID_VERIFICATION_LEVELS:
            raise RegistryTransitionError(
                f"Invalid verification_level {verification_level!r}; valid={sorted(VALID_VERIFICATION_LEVELS)}"
            )
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT state, verification_level, verification_evidence_json FROM harnesses WHERE harness_id = ?",
                (harness_id,),
            ).fetchone()
            if row is None:
                con.execute("ROLLBACK")
                raise KeyError(f"Unknown harness_id: {harness_id!r}")
            cur_state = row["state"]
            if to_state not in ALLOWED_TRANSITIONS.get(cur_state, frozenset()):
                con.execute("ROLLBACK")
                raise RegistryTransitionError(
                    f"Illegal lifecycle transition {cur_state} -> {to_state} for {harness_id}"
                )

            if to_state in {"Quarantined", "Invalidated"}:
                new_vlevel = "unverified"
                new_vev = "{}"
            elif to_state == "Verified":
                if verification_level not in PROMOTABLE_VERIFICATION_LEVELS:
                    con.execute("ROLLBACK")
                    raise RegistryTransitionError(
                        f"Transition to Verified requires verification_level in {sorted(PROMOTABLE_VERIFICATION_LEVELS)}"
                    )
                if not isinstance(verification_evidence, dict) or len(verification_evidence) == 0:
                    con.execute("ROLLBACK")
                    raise RegistryTransitionError(
                        "Transition to Verified requires non-empty verification_evidence dict"
                    )
                new_vlevel = verification_level
                new_vev = canonical_json(verification_evidence)
            elif to_state == "Active":
                new_vlevel = verification_level or row["verification_level"]
                new_vev = (
                    canonical_json(verification_evidence)
                    if verification_evidence is not None
                    else row["verification_evidence_json"]
                )
                if cur_state != "Verified" or new_vlevel not in PROMOTABLE_VERIFICATION_LEVELS:
                    con.execute("ROLLBACK")
                    raise RegistryTransitionError(
                        f"Cannot activate {harness_id} from {cur_state} with vlevel={new_vlevel!r}"
                    )
            else:
                new_vlevel = verification_level or row["verification_level"]
                new_vev = (
                    canonical_json(verification_evidence)
                    if verification_evidence is not None
                    else row["verification_evidence_json"]
                )

            if self.scope == "shared":
                self._check_shared_sanitization(new_vev, reason)

            con.execute(
                "UPDATE harnesses SET state = ?, verification_level = ?, verification_evidence_json = ?, updated_at = ? "
                "WHERE harness_id = ?",
                (to_state, new_vlevel, new_vev, time.time(), harness_id),
            )
            self._record_history(
                con,
                harness_id,
                "transition",
                cur_state,
                to_state,
                {"reason": reason, "verification_level": new_vlevel},
            )
            con.execute("COMMIT")
        except Exception:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def get(self, harness_id: str) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM harnesses WHERE harness_id = ?", (harness_id,)
            ).fetchone()
            return self._row_to_dict(row) if row is not None else None

    def find_by_hash(self, content_hash: str) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT * FROM harnesses WHERE content_hash = ? ORDER BY updated_at DESC",
                (content_hash,),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def search(self, query: str = "", active_only: bool = False) -> list[dict[str, Any]]:
        with self._connect() as con:
            if active_only:
                rows = con.execute(
                    "SELECT * FROM harnesses WHERE state = 'Active' ORDER BY updated_at DESC"
                ).fetchall()
            else:
                rows = con.execute(
                    "SELECT * FROM harnesses ORDER BY updated_at DESC"
                ).fetchall()
        items = [self._row_to_dict(r) for r in rows]
        q = query.strip().lower()
        if not q:
            return items
        tokens = [t for t in q.replace("-", " ").replace("_", " ").split() if t]
        out = []
        for item in items:
            hay = (item["harness_id"] + " " + item["name"] + " " + item["cjir"].get("description", "")).lower()
            if all(t in hay for t in tokens):
                out.append(item)
        return out

    def record_execution(
        self,
        harness_id: str,
        *,
        success: bool,
        guard_failed: bool = False,
        cpu_ms: float = 0.0,
        tokens_saved_est: float = 0.0,
        max_consecutive_failures: int = 2,
    ) -> dict[str, Any]:
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT state, consecutive_failures FROM harnesses WHERE harness_id = ?",
                (harness_id,),
            ).fetchone()
            if row is None:
                con.execute("ROLLBACK")
                raise KeyError(f"Unknown harness_id: {harness_id!r}")
            new_consec = 0 if success else (row["consecutive_failures"] + 1)
            con.execute(
                """
                UPDATE harnesses
                SET runs = runs + 1,
                    successes = successes + ?,
                    guard_failures = guard_failures + ?,
                    consecutive_failures = ?,
                    total_cpu_ms = total_cpu_ms + ?,
                    tokens_saved_est = tokens_saved_est + ?,
                    updated_at = ?
                WHERE harness_id = ?
                """,
                (
                    1 if success else 0,
                    1 if guard_failed else 0,
                    new_consec,
                    cpu_ms,
                    tokens_saved_est if success else 0.0,
                    time.time(),
                    harness_id,
                ),
            )
            tripped = False
            if not success and new_consec >= max_consecutive_failures and row["state"] == "Active":
                con.execute(
                    "UPDATE harnesses SET state = 'Quarantined', verification_level = 'unverified', "
                    "verification_evidence_json = '{}', updated_at = ? WHERE harness_id = ?",
                    (time.time(), harness_id),
                )
                self._record_history(
                    con,
                    harness_id,
                    "circuit_breaker",
                    "Active",
                    "Quarantined",
                    {"consecutive_failures": new_consec, "guard_failed": guard_failed},
                )
                tripped = True
            con.execute("COMMIT")
            return {"consecutive_failures": new_consec, "circuit_breaker_tripped": tripped}
        except Exception:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def add_counterexample(
        self, harness_id: str, failing_input: dict[str, Any], failure_class: str, detail: str
    ) -> None:
        with self._connect() as con:
            con.execute(
                "INSERT INTO counterexamples (harness_id, input_json, failure_class, detail, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (harness_id, canonical_json(failing_input), failure_class, detail, time.time()),
            )

    def get_counterexamples(self, harness_id: str) -> list[dict[str, Any]]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT input_json, failure_class, detail, created_at FROM counterexamples WHERE harness_id = ? ORDER BY id ASC",
                (harness_id,),
            ).fetchall()
        return [
            {
                "input": json.loads(r["input_json"]),
                "failure_class": r["failure_class"],
                "detail": r["detail"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def invalidate_by_dependency(self, dep_key: str, new_fingerprint: str) -> list[str]:
        invalidated: list[str] = []
        with self._connect() as con:
            rows = con.execute(
                "SELECT harness_id, state, dependencies_json FROM harnesses "
                "WHERE state IN ('Active', 'Verified', 'Tested', 'Quarantined')"
            ).fetchall()
            for r in rows:
                deps = json.loads(r["dependencies_json"])
                if dep_key in deps and deps[dep_key] != new_fingerprint:
                    con.execute(
                        "UPDATE harnesses SET state = 'Invalidated', verification_level = 'unverified', "
                        "verification_evidence_json = '{}', updated_at = ? WHERE harness_id = ?",
                        (time.time(), r["harness_id"]),
                    )
                    self._record_history(
                        con,
                        r["harness_id"],
                        "dependency_invalidation",
                        r["state"],
                        "Invalidated",
                        {"dep_key": dep_key, "old": deps[dep_key], "new": new_fingerprint},
                    )
                    invalidated.append(r["harness_id"])
        return invalidated

    def promote_to_shared(self, harness_id: str, shared_registry: "CapabilityRegistry") -> str:
        item = self.get(harness_id)
        if item is None:
            raise KeyError(f"Unknown harness_id: {harness_id!r}")
        if item["state"] not in {"Verified", "Active"}:
            raise RegistryTransitionError(
                f"Only Verified or Active harnesses can be promoted to shared scope (got {item['state']})"
            )
        if item["verification_level"] not in PROMOTABLE_VERIFICATION_LEVELS or not item["verification_evidence"]:
            raise RegistryTransitionError("Cannot promote harness lacking valid verification level/evidence")
        prog = CJIRProgram.from_dict(item["cjir"])
        shared_registry.register_harness(
            prog,
            artifact_code=item["artifact_code"],
            dependencies=item["dependencies"],
            origin_model=item["origin_model"],
            origin_adapter=item["origin_adapter"],
            known_limitations=item["known_limitations"],
            parent_version_id=item.get("parent_version_id"),
            initial_state="Generated",
        )
        shared_registry.transition(harness_id, "Tested", reason="promoted_from_project_tested")
        shared_registry.transition(
            harness_id,
            "Verified",
            verification_level=item["verification_level"],
            verification_evidence=item["verification_evidence"],
            reason="promoted_from_project_verified",
        )
        shared_registry.transition(harness_id, "Active", reason="promoted_from_project_active")
        return harness_id

    def rollback(self, harness_id: str) -> str | None:
        """Deprecate current version and re-activate verified parent_version_id atomically."""
        item = self.get(harness_id)
        if item is None:
            raise KeyError(f"Unknown harness_id: {harness_id!r}")
        parent_id = item.get("parent_version_id")
        if not parent_id or parent_id == harness_id:
            return None
        parent = self.get(parent_id)
        if (
            parent is None
            or parent["verification_level"] not in PROMOTABLE_VERIFICATION_LEVELS
            or not parent["verification_evidence"]
        ):
            return None
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            con.execute(
                "UPDATE harnesses SET state = 'Deprecated', updated_at = ? WHERE harness_id = ?",
                (time.time(), harness_id),
            )
            self._record_history(con, harness_id, "rollback_deprecate", item["state"], "Deprecated", {"to": parent_id})
            if parent["state"] == "Deprecated":
                con.execute(
                    "UPDATE harnesses SET state = 'Active', updated_at = ? WHERE harness_id = ?",
                    (time.time(), parent_id),
                )
                self._record_history(con, parent_id, "rollback_reactivate", "Deprecated", "Active", {"from": harness_id})
            con.execute("COMMIT")
            return parent_id
        except Exception:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def export_bundle(self, harness_ids: list[str] | None = None) -> dict[str, Any]:
        items = (
            [x for hid in harness_ids if (x := self.get(hid)) is not None]
            if harness_ids is not None
            else self.search()
        )
        return {"schema": "cjit.registry.bundle.v1", "scope": self.scope, "items": items}

    def import_bundle(self, bundle: dict[str, Any]) -> list[str]:
        imported: list[str] = []
        for item in bundle.get("items", []):
            prog = CJIRProgram.from_dict(item["cjir"])
            if self.get(prog.program_id) is not None:
                continue
            self.register_harness(
                prog,
                artifact_code=item.get("artifact_code"),
                dependencies=item.get("dependencies"),
                origin_model=item.get("origin_model", "imported"),
                origin_adapter=item.get("origin_adapter", "import"),
                known_limitations=item.get("known_limitations"),
                initial_state="Generated",
            )
            self.transition(prog.program_id, "Quarantined", reason="imported_requires_local_verification")
            imported.append(prog.program_id)
        return imported

    def stats(self) -> dict[str, Any]:
        with self._connect() as con:
            rows = con.execute("SELECT state, COUNT(*) AS cnt FROM harnesses GROUP BY state").fetchall()
            agg = con.execute(
                "SELECT COALESCE(SUM(runs),0), COALESCE(SUM(successes),0), "
                "COALESCE(SUM(guard_failures),0), COALESCE(SUM(total_cpu_ms),0.0), "
                "COALESCE(SUM(tokens_saved_est),0.0) FROM harnesses"
            ).fetchone()
        return {
            "scope": self.scope,
            "db_path": str(self.db_path),
            "by_state": {r["state"]: r["cnt"] for r in rows},
            "total_runs": agg[0],
            "total_successes": agg[1],
            "total_guard_failures": agg[2],
            "total_cpu_ms": agg[3],
            "tokens_saved_est": agg[4],
        }

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "harness_id": row["harness_id"],
            "name": row["name"],
            "version": row["version"],
            "content_hash": row["content_hash"],
            "scope": row["scope"],
            "state": row["state"],
            "cjir": json.loads(row["cjir_json"]),
            "artifact_code": row["artifact_code"],
            "input_contract": json.loads(row["input_contract_json"]),
            "output_contract": json.loads(row["output_contract_json"]),
            "guards": json.loads(row["guards_json"]),
            "dependencies": json.loads(row["dependencies_json"]),
            "origin_model": row["origin_model"],
            "origin_adapter": row["origin_adapter"],
            "verification_level": row["verification_level"],
            "verification_evidence": json.loads(row["verification_evidence_json"]),
            "known_limitations": json.loads(row["known_limitations_json"]),
            "parent_version_id": row["parent_version_id"],
            "runs": row["runs"],
            "successes": row["successes"],
            "guard_failures": row["guard_failures"],
            "consecutive_failures": row["consecutive_failures"],
            "total_cpu_ms": row["total_cpu_ms"],
            "tokens_saved_est": row["tokens_saved_est"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
