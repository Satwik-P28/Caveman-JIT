"""Persistent content-addressed SQLite capability registry with strict lifecycle gates."""

from __future__ import annotations

from contextlib import closing
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import stat
import sys
import threading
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
    r"|hf_[A-Za-z0-9]{20,}"
    r"|(?:AKIA|ASIA)[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_-]{30,}"
    r"|xox[baprs]-[A-Za-z0-9-]{16,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|Bearer\s+[A-Za-z0-9._-]{16,}"
    r"|https?://[^:@/\s]+:[^@/\s]+@"
    r"|(?:api[_-]?key|secret[_-]?key|access[_-]?token|password)\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{12,}"
    r"|/opt/antigravity/tokens"
    r")",
    re.I,
)

_PRIVATE_PATH_PAT = re.compile(
    r"(/(?:home|Users)/[A-Za-z0-9_.-]+(?:/|[\"'\s,;\]\}]|$)|/root(?:/|[\"'\s,;\]\}]|$)|/(?:tmp|var)/[^\s\"'\];,\}>]+|~/\.(?:ssh|aws|gnupg|config)|/etc/(?:passwd|shadow)|(?i:[A-Z]:\\Users\\))"
)

_RESERVED_PRIMITIVE_PREFIXES = ("swe.", "sci.", "res.", "infra.")


def default_project_registry_path(workspace_root: Path | str) -> Path:
    return Path(workspace_root).resolve() / ".cjit" / "registry.sqlite"


def default_shared_registry_path() -> Path:
    cjit_home = Path(os.environ.get("CJIT_HOME", Path.home() / ".cjit"))
    return cjit_home / "shared_registry.sqlite"


class RegistryTransitionError(ValueError):
    """Raised on illegal lifecycle transition or unverified promotion."""


def _load_or_create_hmac_key(key_path: Path) -> bytes:
    """Atomically load or initialize a per-registry 0o600 32-byte verifier HMAC key."""
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    if key_path.exists() or os.path.islink(key_path):
        st = os.lstat(key_path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise RegistryTransitionError(f"Refusing non-regular verifier key file: {key_path}")
        if (st.st_mode & 0o077) != 0:
            os.chmod(key_path, 0o600)
        fd = os.open(str(key_path), os.O_RDONLY | nofollow)
        try:
            data = bytes.fromhex(os.read(fd, 256).decode("ascii").strip())
        finally:
            os.close(fd)
        if len(data) < 32:
            raise RegistryTransitionError("Corrupted verifier HMAC key (insufficient length)")
        return data

    raw = secrets.token_bytes(32)
    tmp_path = key_path.parent / f".{key_path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow
    fd = os.open(str(tmp_path), flags, 0o600)
    try:
        os.write(fd, raw.hex().encode("ascii"))
    finally:
        os.close(fd)
    try:
        os.link(str(tmp_path), str(key_path))
    except FileExistsError:
        pass
    finally:
        try:
            os.unlink(str(tmp_path))
        except OSError:
            pass
    st = os.lstat(key_path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise RegistryTransitionError(f"Refusing non-regular verifier key file: {key_path}")
    fd2 = os.open(str(key_path), os.O_RDONLY | nofollow)
    try:
        return bytes.fromhex(os.read(fd2, 256).decode("ascii").strip())
    finally:
        os.close(fd2)


class CapabilityRegistry:
    """Transactional WAL SQLite registry supporting concurrent Claude Code & Codex access."""

    def __init__(self, db_path: Path | str, scope: str = "project_private") -> None:
        if scope not in {"project_private", "shared"}:
            raise ValueError(f"Invalid scope: {scope!r}")
        self.db_path = Path(db_path)
        self.scope = scope
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._verifier_key_path = self.db_path.parent / f".{self.db_path.stem}.verifier.key"
        self.verifier_hmac_key: bytes = _load_or_create_hmac_key(self._verifier_key_path)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=10000")
        con.execute("PRAGMA foreign_keys=ON")
        return con

    def _init_schema(self) -> None:
        for attempt in range(5):
            try:
                with closing(self._connect()) as con:
                    con.execute("PRAGMA journal_mode=WAL")
                    con.execute("PRAGMA synchronous=NORMAL")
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
                return
            except sqlite3.OperationalError as exc:
                if "locked" in str(exc).lower() and attempt < 4:
                    time.sleep(0.05 * (attempt + 1))
                    continue
                raise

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

    def _check_shared_sanitization(
        self, *texts: str | None, source_workspace_root: str | None = None
    ) -> None:
        combined = "\n".join(t for t in texts if t)
        if _SECRET_PAT.search(combined):
            raise RegistryTransitionError(
                "Refusing shared-registry write: possible secret or token pattern detected"
            )
        if _PRIVATE_PATH_PAT.search(combined):
            raise RegistryTransitionError(
                "Refusing shared-registry write: private home/user/temp path detected; parameterize before sharing"
            )
        if source_workspace_root:
            ws_str = str(Path(source_workspace_root).resolve())
            if len(ws_str) > 3 and ws_str in combined:
                raise RegistryTransitionError(
                    "Refusing shared-registry write: private source workspace path embedded in payload"
                )

    def _validate_verification_evidence(
        self,
        verification_level: str,
        ev: dict[str, Any],
        *,
        expected_content_hash: str | None = None,
        expected_artifact_code: str | None = None,
    ) -> None:
        from ..verification.layered import compute_evidence_hmac

        if any(ev.get(k) is False for k in ("passed", "ok", "valid")):
            raise RegistryTransitionError("Verification evidence explicitly reports failure (passed/ok/valid=False)")

        if self.scope == "shared" and "layers" not in ev:
            raise RegistryTransitionError(
                "Shared scope requires structured layered verification bundle ('layers' + bound content_hash)"
            )

        bound_hash = ev.get("program_content_hash") or ev.get("content_hash")
        require_strict_fields = self.scope == "shared" or "layers" in ev
        if expected_content_hash:
            if require_strict_fields and not bound_hash:
                raise RegistryTransitionError(
                    "Evidence missing required program_content_hash/content_hash binding (replay rejected)"
                )
            if bound_hash is not None and bound_hash != expected_content_hash:
                raise RegistryTransitionError(
                    f"Evidence content_hash {bound_hash!r} != harness content_hash {expected_content_hash!r} (replay rejected)"
                )

        if expected_artifact_code is not None:
            actual_art_hash = f"sha256:{hashlib.sha256(expected_artifact_code.encode('utf-8')).hexdigest()}"
            if require_strict_fields and ev.get("artifact_sha256") is None:
                raise RegistryTransitionError("Evidence missing required artifact_sha256 binding")
            if ev.get("artifact_sha256") is not None and ev.get("artifact_sha256") != actual_art_hash:
                raise RegistryTransitionError("Evidence artifact_sha256 mismatch against stored artifact_code")
        if "layers" in ev:
            if ev.get("passed") is not True:
                raise RegistryTransitionError("Bundle verification_evidence must have passed=True")
            if ev.get("highest_level") != verification_level:
                raise RegistryTransitionError(
                    f"Claimed verification_level {verification_level!r} != bundle highest_level {ev.get('highest_level')!r}"
                )
            if "evidence_digest" not in ev:
                raise RegistryTransitionError("VerificationBundle missing required evidence_digest field")
            expected_dig = (
                "sha256:"
                + hashlib.sha256(
                    canonical_json(
                        {
                            "program_content_hash": ev.get("program_content_hash", ""),
                            "artifact_sha256": ev.get("artifact_sha256"),
                            "highest_level": ev.get("highest_level"),
                            "layers": ev.get("layers", []),
                            "env_fingerprint": ev.get("env_fingerprint") or {},
                        }
                    ).encode("utf-8")
                ).hexdigest()
            )
            if ev["evidence_digest"] != expected_dig:
                raise RegistryTransitionError(
                    "VerificationBundle evidence_digest integrity check failed (tampered evidence)"
                )
            env_fp = ev.get("env_fingerprint")
            if env_fp is not None:
                if not isinstance(env_fp, dict) or (
                    env_fp.get("python") and env_fp.get("python") != sys.version.split()[0]
                ):
                    raise RegistryTransitionError(
                        f"VerificationBundle env_fingerprint mismatch (expected python={sys.version.split()[0]})"
                    )
            elif self.scope == "shared":
                raise RegistryTransitionError("Shared scope requires env_fingerprint in VerificationBundle")

            if self.scope == "shared" or "evidence_hmac" in ev:
                expected_hmac = compute_evidence_hmac(ev, self.verifier_hmac_key)
                provided_hmac = ev.get("evidence_hmac")
                if not isinstance(provided_hmac, str) or not hmac.compare_digest(provided_hmac, expected_hmac):
                    raise RegistryTransitionError(
                        "VerificationBundle HMAC authenticity verification failed (forged or cross-registry evidence)"
                    )

            layer_map = {lr.get("layer"): lr for lr in ev.get("layers", []) if isinstance(lr, dict)}
            req_layer = {
                "typed": "V1_typed",
                "contract": "V2_contract",
                "pbt": "V3_pbt",
                "smt_proven": "V4_smt",
            }.get(verification_level)
            if req_layer and (req_layer not in layer_map or layer_map[req_layer].get("passed") is not True):
                raise RegistryTransitionError(
                    f"Bundle lacks passed {req_layer} evidence for verification_level={verification_level!r}"
                )
        else:
            if verification_level == "smt_proven":
                raise RegistryTransitionError(
                    "Claiming smt_proven requires structured layered verification bundle with V4_smt Z3 proof"
                )
            has_pos = (
                ev.get("passed") is True
                or ev.get("ok") is True
                or ev.get("pass") is True
                or ev.get("valid") is True
                or (isinstance(ev.get("tests"), int) and ev["tests"] > 0)
            )
            if not has_pos:
                raise RegistryTransitionError(
                    "verification_evidence must contain an explicit positive pass indicator (passed/ok/pass/valid=True or tests>0)"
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
            if program.program_id.startswith(_RESERVED_PRIMITIVE_PREFIXES) or program.name.startswith(_RESERVED_PRIMITIVE_PREFIXES):
                raise RegistryTransitionError(
                    f"Shared harness cannot shadow built-in primitive prefix: {program.program_id!r} / {program.name!r}"
                )
            self._check_shared_sanitization(
                cjir_json, artifact_code, deps_json, lim_json, origin_model, origin_adapter
            )

        with closing(self._connect()) as con:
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
        with closing(self._connect()) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
                row = con.execute(
                    "SELECT state, content_hash, artifact_code, verification_level, verification_evidence_json "
                    "FROM harnesses WHERE harness_id = ?",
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
                    self._validate_verification_evidence(
                        verification_level,
                        verification_evidence,
                        expected_content_hash=row["content_hash"],
                        expected_artifact_code=row["artifact_code"],
                    )
                    new_vlevel = verification_level
                    new_vev = canonical_json(verification_evidence)
                elif to_state == "Active":
                    new_vlevel = verification_level or row["verification_level"]
                    if verification_evidence is not None:
                        self._validate_verification_evidence(
                            new_vlevel,
                            verification_evidence,
                            expected_content_hash=row["content_hash"],
                            expected_artifact_code=row["artifact_code"],
                        )
                        new_vev = canonical_json(verification_evidence)
                    else:
                        existing_ev = json.loads(row["verification_evidence_json"])
                        self._validate_verification_evidence(
                            new_vlevel,
                            existing_ev,
                            expected_content_hash=row["content_hash"],
                            expected_artifact_code=row["artifact_code"],
                        )
                        new_vev = row["verification_evidence_json"]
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

    def get(self, harness_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as con:
            row = con.execute(
                "SELECT * FROM harnesses WHERE harness_id = ?", (harness_id,)
            ).fetchone()
            return self._row_to_dict(row) if row is not None else None

    def find_by_hash(self, content_hash: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT * FROM harnesses WHERE content_hash = ? ORDER BY updated_at DESC",
                (content_hash,),
            ).fetchall()
            return [self._row_to_dict(r) for r in rows]

    def search(self, query: str = "", active_only: bool = False) -> list[dict[str, Any]]:
        with closing(self._connect()) as con:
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
        immediate_invalidate: bool = False,
        cpu_ms: float = 0.0,
        tokens_saved_est: float = 0.0,
        max_consecutive_failures: int = 2,
    ) -> dict[str, Any]:
        with closing(self._connect()) as con:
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
                if not success and row["state"] == "Active":
                    if immediate_invalidate and guard_failed:
                        con.execute(
                            "UPDATE harnesses SET state = 'Invalidated', verification_level = 'unverified', "
                            "verification_evidence_json = '{}', updated_at = ? WHERE harness_id = ?",
                            (time.time(), harness_id),
                        )
                        self._record_history(
                            con,
                            harness_id,
                            "dependency_drift_invalidate",
                            "Active",
                            "Invalidated",
                            {"consecutive_failures": new_consec, "guard_failed": True},
                        )
                        tripped = True
                    elif new_consec >= max_consecutive_failures:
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

    def add_counterexample(
        self, harness_id: str, failing_input: dict[str, Any], failure_class: str, detail: str
    ) -> None:
        with closing(self._connect()) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
                con.execute(
                    "INSERT INTO counterexamples (harness_id, input_json, failure_class, detail, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (harness_id, canonical_json(failing_input), failure_class, detail, time.time()),
                )
                con.execute("COMMIT")
            except Exception:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise

    def get_counterexamples(self, harness_id: str) -> list[dict[str, Any]]:
        with closing(self._connect()) as con:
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
        with closing(self._connect()) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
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
                con.execute("COMMIT")
            except Exception:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
        return invalidated

    def promote_to_shared(
        self,
        harness_id: str,
        shared_registry: "CapabilityRegistry",
        *,
        source_workspace_root: Path | str | None = None,
    ) -> str:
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
        from ..primitives import build_default_primitives
        from ..verification.layered import compute_evidence_hmac, run_layered_verification

        ws_str = str(Path(source_workspace_root).resolve()) if source_workspace_root else None
        # Always enforce secret/private-path sanitization regardless of whether source_workspace_root was supplied
        shared_registry._check_shared_sanitization(
            canonical_json(item["cjir"]),
            item["artifact_code"],
            canonical_json(item["dependencies"]),
            canonical_json(item["known_limitations"]),
            canonical_json(item.get("counterexamples", [])),
            source_workspace_root=ws_str,
        )

        # Live local re-verification of V0 syntax & V1 CJIR contract with full default primitive specs
        recheck = run_layered_verification(
            prog,
            available_primitives=build_default_primitives().all_specs(),
            artifact_code=item["artifact_code"],
            hmac_key=shared_registry.verifier_hmac_key,
        )
        if not recheck.passed:
            raise RegistryTransitionError(f"Promotion re-verification failed: {recheck.to_dict()}")

        orig_ev = item["verification_evidence"]
        has_custom_exec = any(n.kind == "SANDBOX_EXEC" for n in prog.nodes) or item["artifact_code"] is not None
        if "layers" in orig_ev:
            self._validate_verification_evidence(
                item["verification_level"],
                orig_ev,
                expected_content_hash=item["content_hash"],
                expected_artifact_code=item["artifact_code"],
            )
            orig_hmac = orig_ev.get("evidence_hmac")
            hmac_ok = isinstance(orig_hmac, str) and hmac.compare_digest(
                orig_hmac, compute_evidence_hmac(orig_ev, self.verifier_hmac_key)
            )
            if hmac_ok:
                target_level = item["verification_level"]
                shared_ev = dict(orig_ev)
                shared_ev["evidence_hmac"] = compute_evidence_hmac(shared_ev, shared_registry.verifier_hmac_key)
            else:
                if has_custom_exec:
                    raise RegistryTransitionError(
                        "Cannot promote SANDBOX_EXEC or custom artifact harness without project verifier HMAC authenticity"
                    )
                # Do not launder unauthenticated claims (e.g. forged smt_proven/pbt) into shared registry
                target_level = recheck.highest_level
                shared_ev = recheck.to_dict()
        else:
            if has_custom_exec:
                raise RegistryTransitionError(
                    "Cannot promote artifact_code or SANDBOX_EXEC harness without full layered evidence bundle"
                )
            # Legacy unstructured project_private evidence demotes honestly to live recheck level (typed)
            target_level = recheck.highest_level
            shared_ev = recheck.to_dict()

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
            verification_level=target_level,
            verification_evidence=shared_ev,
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
        with closing(self._connect()) as con:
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
            if self.scope == "shared":
                self._check_shared_sanitization(
                    canonical_json(item["cjir"]),
                    item.get("artifact_code"),
                    canonical_json(item.get("dependencies", {})),
                    canonical_json(item.get("known_limitations", [])),
                )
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
        with closing(self._connect()) as con:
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
