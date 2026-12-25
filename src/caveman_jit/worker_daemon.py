"""Workspace-scoped persistent local worker daemon eliminating cold Python/SQLite/module startup."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import secrets
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

from .primitives import build_default_primitives
from .runtime import execute_unified
from .scheduler.engine import BoundedExecutionEngine


def _ensure_private_run_dir(base: Path) -> Path:
    """Ensure a private non-symlink 0o700 socket directory owned by the current UID."""
    run_dir = base / f"cjit_run_{os.getuid()}"
    if run_dir.is_symlink():
        raise PermissionError(f"Refusing symlinked socket runtime directory {run_dir}")
    if not run_dir.exists():
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = os.lstat(run_dir)
    if st.st_uid != os.getuid():
        raise PermissionError(f"Socket runtime directory {run_dir} not owned by uid {os.getuid()}")
    if os.path.islink(run_dir):
        raise PermissionError(f"Socket runtime directory {run_dir} became symlink")
    os.chmod(run_dir, 0o700)
    return run_dir


def _resolve_socket_and_meta_paths(workspace_root: Path | str) -> tuple[Path, Path, Path]:
    ws = Path(workspace_root).resolve()
    cjit_dir = ws / ".cjit"
    cjit_dir.mkdir(parents=True, exist_ok=True)
    meta_path = cjit_dir / "worker.meta.json"
    pid_path = cjit_dir / "worker.pid"
    digest = hashlib.sha256(str(ws).encode("utf-8")).hexdigest()[:16]
    runtime_base = Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())
    sock_dir = _ensure_private_run_dir(runtime_base)
    sock_path = sock_dir / f"w_{digest}.sock"
    if len(str(sock_path)) > 96:
        sock_dir = _ensure_private_run_dir(Path("/tmp"))
        sock_path = sock_dir / f"w_{digest}.sock"
    return sock_path, meta_path, pid_path


def _send_framed(conn: socket.socket, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode("utf-8") + b"\n"
    conn.sendall(raw)


def _recv_line_json(conn: socket.socket, max_bytes: int = 8 * 1024 * 1024) -> dict[str, Any]:
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = conn.recv(65536)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise ValueError("Worker IPC payload exceeded 8MB safety limit")
        nl = chunk.find(b"\n")
        if nl != -1:
            chunks.append(chunk[:nl])
            break
        chunks.append(chunk)
    raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not raw:
        raise ValueError("Empty IPC payload")
    obj = json.loads(raw)
    if not isinstance(obj, dict):
        raise ValueError("IPC payload must be a JSON object")
    return obj


def _write_private_meta(meta_path: Path, data: dict[str, Any]) -> None:
    if meta_path.is_symlink():
        meta_path.unlink()
    fd = os.open(
        str(meta_path),
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(data, indent=2, sort_keys=True))


def _read_auth_token(workspace_root: Path | str) -> str:
    _, meta_path, _ = _resolve_socket_and_meta_paths(workspace_root)
    if meta_path.is_symlink() or not meta_path.exists():
        return ""
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    return str(meta.get("auth_token", ""))


class WorkspaceWorkerServer:
    """Single-workspace same-UID + token-authenticated Unix socket daemon."""

    def __init__(
        self,
        workspace_root: Path | str,
        *,
        idle_timeout_s: float = 300.0,
        max_workers: int = 4,
    ) -> None:
        self.ws = Path(workspace_root).resolve()
        self.idle_timeout_s = max(5.0, float(idle_timeout_s))
        self.sock_path, self.meta_path, self.pid_path = _resolve_socket_and_meta_paths(self.ws)
        self.auth_token = secrets.token_hex(32)
        self.primitives = build_default_primitives()
        self.engine = BoundedExecutionEngine(self.primitives, max_workers=max_workers)
        self._cli_lock = threading.Lock()
        self._last_active = time.monotonic()
        self._stop_event = threading.Event()
        self._server_sock: socket.socket | None = None
        self._requests_served = 0

    def _verify_peer(self, conn: socket.socket) -> None:
        if hasattr(socket, "SO_PEERCRED"):
            cred = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
            _pid, peer_uid, _gid = struct.unpack("3i", cred)
            if peer_uid != os.getuid():
                raise PermissionError(f"Rejected peer UID {peer_uid} != {os.getuid()}")

    def _handle_request(self, req: dict[str, Any]) -> dict[str, Any]:
        # Verify workspace session auth token before servicing any command (R4-04)
        supplied_token = str(req.get("auth_token", ""))
        if not supplied_token or not hmac.compare_digest(supplied_token, self.auth_token):
            return {"ok": False, "rc": 2, "error": "Worker IPC authentication failed: invalid or missing auth_token"}

        self._last_active = time.monotonic()
        self._requests_served += 1
        cmd = str(req.get("cmd", ""))
        req_ws = req.get("workspace")
        if req_ws is not None and Path(str(req_ws)).resolve() != self.ws:
            return {"ok": False, "rc": 2, "error": f"Workspace isolation violation: bound to {self.ws}"}

        if cmd == "ping":
            return {
                "ok": True,
                "rc": 0,
                "pid": os.getpid(),
                "workspace": str(self.ws),
                "requests_served": self._requests_served,
                "node_cache_entries": self.engine.node_cache_stats()["entries"],
            }
        if cmd == "stop":
            self._stop_event.set()
            return {"ok": True, "rc": 0, "status": "stopping"}
        if cmd == "batch":
            tasks = req.get("tasks", [])
            if not isinstance(tasks, list):
                return {"ok": False, "rc": 1, "error": "tasks must be list"}
            res = self.engine.execute_batch(
                tasks,
                workspace_root=self.ws,
                enable_coalescing=bool(req.get("coalesce", True)),
            )
            return {"ok": True, "rc": 0 if res["failed"] == 0 else 1, "data": res}
        if cmd == "exec":
            rc, data = execute_unified(
                req.get("target_or_spec"),
                workspace_root=self.ws,
                inputs=req.get("inputs"),
                adapter=str(req.get("adapter", "cli")),
                model=str(req.get("model", "host")),
                scope=str(req.get("scope", "project_private")),
                workers=int(req.get("workers", 4)),
                activate=bool(req.get("activate", False)),
                record_trace=bool(req.get("record_trace", False)),
                trace_id=req.get("trace_id"),
                compact_mode=bool(req.get("compact", True)),
                primitives=self.primitives,
                engine=self.engine,
            )
            return {"ok": rc == 0, "rc": int(rc), "data": data}
        if cmd == "cli":
            argv = req.get("argv", [])
            if not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
                return {"ok": False, "rc": 2, "error": "argv must be list[str]"}
            from .cli import main as cli_main

            out_buf = io.StringIO()
            err_buf = io.StringIO()
            with self._cli_lock:
                with redirect_stdout(out_buf), redirect_stderr(err_buf):
                    try:
                        rc = int(cli_main(argv))
                    except SystemExit as exc:
                        rc = int(exc.code) if isinstance(exc.code, int) else 1
                    except Exception as exc:
                        rc = 1
                        err_buf.write(str(exc) + "\n")
            return {
                "ok": rc == 0,
                "rc": rc,
                "stdout": out_buf.getvalue(),
                "stderr": err_buf.getvalue(),
            }
        return {"ok": False, "rc": 2, "error": f"Unknown worker command: {cmd!r}"}

    def _serve_conn(self, conn: socket.socket) -> None:
        with conn:
            try:
                self._verify_peer(conn)
                req = _recv_line_json(conn)
                resp = self._handle_request(req)
            except Exception as exc:
                resp = {"ok": False, "rc": 1, "error": str(exc)}
            try:
                _send_framed(conn, resp)
            except OSError:
                pass

    def serve_forever(self) -> None:
        if self.sock_path.exists() or self.sock_path.is_symlink():
            self.sock_path.unlink()
        old_umask = os.umask(0o077)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            srv.bind(str(self.sock_path))
            os.chmod(self.sock_path, 0o600)
            srv.listen(64)
            srv.settimeout(1.0)
        finally:
            os.umask(old_umask)
        self._server_sock = srv

        self.pid_path.write_text(str(os.getpid()), encoding="utf-8")
        _write_private_meta(
            self.meta_path,
            {
                "pid": os.getpid(),
                "uid": os.getuid(),
                "workspace": str(self.ws),
                "sock_path": str(self.sock_path),
                "auth_token": self.auth_token,
                "idle_timeout_s": self.idle_timeout_s,
                "started_at": time.time(),
            },
        )
        try:
            while not self._stop_event.is_set():
                if (time.monotonic() - self._last_active) >= self.idle_timeout_s:
                    break
                try:
                    conn, _ = srv.accept()
                except TimeoutError:
                    continue
                except OSError:
                    break
                self._serve_conn(conn)
        finally:
            try:
                srv.close()
            except OSError:
                pass
            self.engine.close()
            for p in (self.sock_path, self.pid_path, self.meta_path):
                try:
                    if p.exists() or p.is_symlink():
                        p.unlink()
                except OSError:
                    pass


def query_worker(
    workspace_root: Path | str,
    payload: dict[str, Any],
    *,
    timeout_s: float = 15.0,
    include_meta_token: bool = True,
) -> dict[str, Any]:
    sock_path, _, _ = _resolve_socket_and_meta_paths(workspace_root)
    if not sock_path.exists():
        raise FileNotFoundError(f"Worker socket not found at {sock_path}")
    msg = dict(payload)
    if include_meta_token and "auth_token" not in msg:
        tok = _read_auth_token(workspace_root)
        if tok:
            msg["auth_token"] = tok
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    client.settimeout(timeout_s)
    with client:
        client.connect(str(sock_path))
        _send_framed(client, msg)
        return _recv_line_json(client)


def worker_status(workspace_root: Path | str) -> dict[str, Any]:
    sock_path, meta_path, pid_path = _resolve_socket_and_meta_paths(workspace_root)
    if not sock_path.exists():
        return {"running": False, "sock_path": str(sock_path), "meta_exists": meta_path.exists()}
    try:
        resp = query_worker(workspace_root, {"cmd": "ping"}, timeout_s=1.5)
        return {"running": bool(resp.get("ok")), "sock_path": str(sock_path), **resp}
    except Exception as exc:
        return {"running": False, "sock_path": str(sock_path), "error": str(exc), "pid_file": pid_path.exists()}


def start_worker(
    workspace_root: Path | str,
    *,
    idle_timeout_s: float = 300.0,
    wait_s: float = 4.0,
    python_executable: str | None = None,
) -> dict[str, Any]:
    ws = Path(workspace_root).resolve()
    cur = worker_status(ws)
    if cur.get("running"):
        return {**cur, "already_running": True}
    py = python_executable or sys.executable
    pkg_src = str(Path(__file__).resolve().parent.parent)
    env = dict(os.environ)
    old_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pkg_src}:{old_pp}" if old_pp else pkg_src
    proc = subprocess.Popen(
        [
            py,
            "-m",
            "caveman_jit.cli",
            "--workspace",
            str(ws),
            "worker",
            "serve",
            "--idle-timeout",
            str(idle_timeout_s),
        ],
        cwd=str(ws),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        st = worker_status(ws)
        if st.get("running"):
            return {**st, "spawned_pid": proc.pid, "already_running": False}
        if proc.poll() is not None:
            break
        time.sleep(0.03)
    return {"running": False, "error": "Worker failed to become ready before timeout", "pid": proc.pid}


def stop_worker(workspace_root: Path | str, *, wait_s: float = 2.0) -> dict[str, Any]:
    ws = Path(workspace_root).resolve()
    sock_path, meta_path, pid_path = _resolve_socket_and_meta_paths(ws)
    if not sock_path.exists():
        return {"stopped": True, "was_running": False}
    try:
        query_worker(ws, {"cmd": "stop"}, timeout_s=1.5)
    except Exception:
        if pid_path.exists():
            try:
                pid = int(pid_path.read_text().strip())
                os.kill(pid, signal.SIGTERM)
            except Exception:
                pass
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline and sock_path.exists():
        time.sleep(0.02)
    return {"stopped": not sock_path.exists(), "was_running": True}
