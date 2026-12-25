"""Fail-closed OS kernel isolation using bubblewrap (bwrap) and POSIX rlimits."""

from __future__ import annotations

import json
import os
import secrets
import signal
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence


class SandboxUnavailableError(RuntimeError):
    """Raised when required OS kernel isolation is unavailable (fail-closed)."""


class SandboxExecutionError(RuntimeError):
    """Raised when sandboxed execution fails, times out, or exceeds limits."""


@dataclass(frozen=True)
class IsolationStatus:
    available: bool
    backend: str
    python_path: str
    bwrap_path: str | None
    network_isolated: bool
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "backend": self.backend,
            "python_path": self.python_path,
            "bwrap_path": self.bwrap_path,
            "network_isolated": self.network_isolated,
            "reason": self.reason,
        }


def _find_system_python() -> str:
    """Prefer system Python mounted under /usr/bin inside bwrap."""
    for candidate in ("/usr/bin/python3", "/bin/python3"):
        if os.path.exists(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return sys.executable


def _base_bwrap_args(
    bwrap_path: str,
    scratch_dir: Path | None = None,
    ro_workspace: Path | None = None,
    tmpfs_size_bytes: int = 1024 * 1024,
) -> list[str]:
    args = [
        bwrap_path,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--ro-bind", "/usr", "/usr",
        "--ro-bind", "/lib", "/lib",
        "--ro-bind-try", "/lib64", "/lib64",
        "--ro-bind", "/bin", "/bin",
        "--proc", "/proc",
        "--dev", "/dev",
        "--size", str(max(65536, int(tmpfs_size_bytes))),
        "--tmpfs", "/tmp",
        "--chdir", "/tmp",
        "--clearenv",
        "--setenv", "PATH", "/usr/bin:/bin",
        "--setenv", "LC_ALL", "C.UTF-8",
        "--setenv", "PYTHONNOUSERSITE", "1",
        "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
        "--setenv", "HOME", "/tmp",
    ]
    if scratch_dir is not None:
        args.extend(["--bind", str(scratch_dir.resolve()), "/scratch"])
    if ro_workspace is not None:
        args.extend(["--ro-bind", str(ro_workspace.resolve()), "/workspace"])
    return args


class IsolationProbe:
    """Probes real kernel namespace isolation capabilities (never assumes AST checks suffice)."""

    _cached: IsolationStatus | None = None

    @classmethod
    def detect(cls, force_refresh: bool = False) -> IsolationStatus:
        if cls._cached is not None and not force_refresh:
            return cls._cached
        bwrap_path = shutil.which("bwrap")
        py_path = _find_system_python()
        if not bwrap_path:
            status = IsolationStatus(
                available=False,
                backend="none",
                python_path=py_path,
                bwrap_path=None,
                network_isolated=False,
                reason="bubblewrap (bwrap) not found on PATH; failing closed for untrusted code",
            )
            cls._cached = status
            return status

        probe_code = (
            "import socket\n"
            "net_blocked = False\n"
            "try:\n"
            "    s = socket.socket()\n"
            "    s.settimeout(0.3)\n"
            "    s.connect(('1.1.1.1', 53))\n"
            "    s.close()\n"
            "except OSError:\n"
            "    net_blocked = True\n"
            "print('OK' if net_blocked else 'NET_OPEN')\n"
        )
        cmd = _base_bwrap_args(bwrap_path) + [py_path, "-I", "-c", probe_code]
        try:
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=5.0,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            status = IsolationStatus(
                available=False,
                backend="none",
                python_path=py_path,
                bwrap_path=bwrap_path,
                network_isolated=False,
                reason=f"bwrap execution failed: {exc}",
            )
            cls._cached = status
            return status

        if proc.returncode == 0 and proc.stdout.strip() == "OK":
            status = IsolationStatus(
                available=True,
                backend="bwrap",
                python_path=py_path,
                bwrap_path=bwrap_path,
                network_isolated=True,
                reason="bwrap --unshare-all verified with network unreachable, bounded tmpfs, and minimal RO mounts",
            )
        else:
            status = IsolationStatus(
                available=False,
                backend="none",
                python_path=py_path,
                bwrap_path=bwrap_path,
                network_isolated=False,
                reason=(
                    f"bwrap probe failed rc={proc.returncode} "
                    f"out={proc.stdout.strip()!r} err={proc.stderr.strip()[:200]!r}"
                ),
            )
        cls._cached = status
        return status


@dataclass(frozen=True)
class SandboxResult:
    ok: bool
    result: Any
    stdout: str
    stderr: str
    elapsed_ms: float
    backend: str
    error: str | None = None


_CHILD_RUNNER_TEMPLATE = r'''
import json, os, sys

res_fd = int(sys.argv[1])
MAX_IN = 2 * 1024 * 1024
raw = sys.stdin.buffer.read(MAX_IN + 1)
if len(raw) > MAX_IN:
    raise RuntimeError("stdin_payload_exceeds_limit")
req = json.loads(raw.decode("utf-8"))
ns = {"__name__": "__cjit_harness__"}
exec(compile(req["code"], "<cjit_untrusted>", "exec"), ns)
fn = ns.get(req["entrypoint"])
if not callable(fn):
    raise RuntimeError(f"Entrypoint {req['entrypoint']!r} not callable")
out = fn(req["inputs"])
encoded = json.dumps(out).encode("utf-8")
with os.fdopen(res_fd, "wb") as wf:
    wf.write(encoded)
'''

_HARNESS_RUNNER_TEMPLATE = r'''
import ctypes, json, math, os, resource, signal, subprocess, sys, threading

# Harden supervisor against ptrace / /proc/pid/mem / /proc/pid/fd inspection by untrusted child
_libc = ctypes.CDLL("libc.so.6", use_errno=True)
if _libc.prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE = 4
    sys.stderr.write("prctl_set_dumpable_failed\n")
    sys.exit(5)

host_res_fd = int(sys.argv[1])
MAX_STDIN = 2 * 1024 * 1024
raw = sys.stdin.buffer.read(MAX_STDIN + 1)
if len(raw) > MAX_STDIN:
    raise RuntimeError("stdin_payload_exceeds_limit")
payload = json.loads(raw.decode("utf-8"))

cpu_s = float(payload["cpu_s"])
cpu_int = max(1, int(math.ceil(cpu_s)))
mem_bytes = max(64, int(payload["mem_mb"])) * 1024 * 1024
fsize = max(1024, int(payload["fsize_bytes"]))
nproc = int(payload["max_procs"])
max_out = int(payload["max_output_bytes"])

def _child_limits():
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_int, cpu_int))
    resource.setrlimit(resource.RLIMIT_AS, (mem_bytes, mem_bytes))
    resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
    resource.setrlimit(resource.RLIMIT_NOFILE, (32, 32))
    resource.setrlimit(resource.RLIMIT_STACK, (8 * 1024 * 1024, 8 * 1024 * 1024))
    if hasattr(resource, "RLIMIT_NPROC"):
        resource.setrlimit(resource.RLIMIT_NPROC, (nproc, nproc))

r_fd, w_fd = os.pipe()
os.set_inheritable(w_fd, True)
child_in = json.dumps({
    "code": payload["code"],
    "inputs": payload["inputs"],
    "entrypoint": payload["entrypoint"],
}).encode("utf-8")

# Close host_res_fd in child via close_fds=True + pass_fds=(w_fd,); isolate process group
child = subprocess.Popen(
    [sys.executable, "-I", "-c", payload["child_code"], str(w_fd)],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
    close_fds=True,
    pass_fds=(w_fd,),
    start_new_session=True,
    preexec_fn=_child_limits,
)
os.close(w_fd)

def _kill_child_group():
    try:
        os.killpg(child.pid, signal.SIGKILL)
    except OSError:
        try:
            child.kill()
        except OSError:
            pass

def _drain_pipe(fd_obj, limit, flag, chunks):
    tot = 0
    try:
        while True:
            b = fd_obj.read(8192)
            if not b:
                break
            tot += len(b)
            if tot > limit:
                flag[0] = True
                _kill_child_group()
                break
            chunks.append(b)
    except OSError:
        pass

res_chunks, out_chunks, err_chunks = [], [], []
res_exc, out_exc, err_exc = [False], [False], [False]
with os.fdopen(r_fd, "rb") as rf:
    tr = threading.Thread(target=_drain_pipe, args=(rf, max_out, res_exc, res_chunks), daemon=True)
    to = threading.Thread(target=_drain_pipe, args=(child.stdout, max_out, out_exc, out_chunks), daemon=True)
    te = threading.Thread(target=_drain_pipe, args=(child.stderr, max_out, err_exc, err_chunks), daemon=True)
    tr.start(); to.start(); te.start()
    try:
        assert child.stdin is not None
        child.stdin.write(child_in)
        child.stdin.close()
    except OSError:
        pass
    rc = child.wait()
    _kill_child_group()  # ensure no lingering grandchildren hold pipe FDs open
    tr.join(timeout=2.0); to.join(timeout=2.0); te.join(timeout=2.0)

u_stdout = b"".join(out_chunks)
u_stderr = b"".join(err_chunks)
if u_stdout:
    sys.stdout.buffer.write(u_stdout[:max_out])
    sys.stdout.buffer.flush()
if u_stderr:
    sys.stderr.buffer.write(u_stderr[:max_out])
    sys.stderr.buffer.flush()
if out_exc[0]:
    sys.stderr.write(f"output_bytes_exceeded:{max_out}\n")
    sys.exit(2)
if err_exc[0]:
    sys.stderr.write(f"stderr_bytes_exceeded:{max_out}\n")
    sys.exit(2)
if res_exc[0]:
    sys.stderr.write(f"result_bytes_exceeded:{max_out}\n")
    sys.exit(2)

usage = resource.getrusage(resource.RUSAGE_CHILDREN)
cpu_used = float(usage.ru_utime + usage.ru_stime)
if cpu_used > cpu_s:
    sys.stderr.write(f"cpu_limit_exceeded:{cpu_used:.3f}s>{cpu_s}s\n")
    sys.exit(3)
if rc != 0:
    if not u_stderr:
        sys.stderr.write(f"exit_code:{rc}\n")
    sys.exit(rc if rc > 0 else 1)

res_raw = b"".join(res_chunks)
if not res_raw:
    sys.stderr.write("untrusted_child_exited_without_result\n")
    sys.exit(4)

with os.fdopen(host_res_fd, "wb") as hf:
    hf.write(res_raw)
'''


def _read_bounded_stream(stream: Any, limit_bytes: int, exceeded_flag: list[bool], chunks: list[bytes], kill_cb: Any) -> None:
    total = 0
    try:
        while True:
            chunk = stream.read(8192)
            if not chunk:
                break
            total += len(chunk)
            if total > limit_bytes:
                exceeded_flag[0] = True
                kill_cb()
                break
            chunks.append(chunk)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


class SandboxedExecutor:
    """Executes untrusted L3 Python code strictly inside bwrap kernel isolation."""

    def __init__(self, force_unavailable: bool = False) -> None:
        self._force_unavailable = force_unavailable

    def status(self) -> IsolationStatus:
        if self._force_unavailable:
            return IsolationStatus(
                available=False,
                backend="forced_disabled",
                python_path=_find_system_python(),
                bwrap_path=None,
                network_isolated=False,
                reason="Kernel isolation disabled by caller/policy; fail-closed enforced",
            )
        return IsolationProbe.detect()

    def run_untrusted_python(
        self,
        code: str,
        inputs: Mapping[str, Any],
        *,
        entrypoint: str = "run",
        capabilities: Sequence[str] = ("PURE",),
        cpu_limit_s: float = 5.0,
        mem_limit_mb: int = 256,
        timeout_s: float = 10.0,
        max_output_bytes: int = 262_144,
        workspace_root: Path | None = None,
    ) -> SandboxResult:
        """Execute untrusted Python inside bwrap. Raises SandboxUnavailableError if unisolated."""
        st = self.status()
        if not st.available or not st.bwrap_path:
            raise SandboxUnavailableError(
                f"Cannot execute untrusted generated code without OS isolation: {st.reason}"
            )

        cap_set = set(capabilities)
        if "FS_WRITE_WORKSPACE" in cap_set:
            raise PermissionError(
                "Untrusted sandboxed execution denies FS_WRITE_WORKSPACE; use explicit host action"
            )

        if timeout_s <= 0:
            return SandboxResult(False, None, "", "", 0.0, st.backend, error=f"timeout_exceeded:{timeout_s}s")

        ro_ws = workspace_root if ("FS_READ_WORKSPACE" in cap_set and workspace_root is not None) else None
        tmpfs_size = 16 * 1024 * 1024 if "FS_WRITE_SCRATCH" in cap_set else 1024 * 1024
        payload = json.dumps(
            {
                "code": code,
                "child_code": _CHILD_RUNNER_TEMPLATE,
                "inputs": dict(inputs),
                "entrypoint": entrypoint,
                "cpu_s": cpu_limit_s,
                "mem_mb": mem_limit_mb,
                "fsize_bytes": max(1024, max_output_bytes),
                "max_output_bytes": max_output_bytes,
                "max_procs": 8 if "SUBPROCESS_BOUNDED" not in cap_set else 32,
            }
        ).encode("utf-8")

        t0 = time.perf_counter()
        host_r_fd, host_w_fd = os.pipe()
        os.set_inheritable(host_w_fd, True)
        res_chunks: list[bytes] = []
        res_exc = [False]
        out_chunks: list[bytes] = []
        err_chunks: list[bytes] = []
        out_exc = [False]
        err_exc = [False]
        timed_out = False
        rc = -1

        try:
            with tempfile.TemporaryDirectory(prefix="cjit_scratch_") as scratch_tmp:
                scratch = Path(scratch_tmp) if "FS_WRITE_SCRATCH" in cap_set else None
                cmd = _base_bwrap_args(
                    st.bwrap_path,
                    scratch_dir=scratch,
                    ro_workspace=ro_ws,
                    tmpfs_size_bytes=tmpfs_size,
                ) + [
                    st.python_path,
                    "-I",
                    "-c",
                    _HARNESS_RUNNER_TEMPLATE,
                    str(host_w_fd),
                ]
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    pass_fds=(host_w_fd,),
                    env={},
                    start_new_session=True,
                    bufsize=0,
                )
                os.close(host_w_fd)
                host_w_fd = -1

                killed = [False]

                def _kill_pg() -> None:
                    if not killed[0]:
                        killed[0] = True
                        try:
                            os.killpg(proc.pid, signal.SIGKILL)
                        except OSError:
                            try:
                                proc.kill()
                            except OSError:
                                pass

                out_limit = max_output_bytes + 512
                err_limit = max_output_bytes + 512
                res_rf = os.fdopen(host_r_fd, "rb")
                host_r_fd = -1

                t_res = threading.Thread(
                    target=_read_bounded_stream,
                    args=(res_rf, max_output_bytes, res_exc, res_chunks, _kill_pg),
                    daemon=True,
                )
                t_out = threading.Thread(
                    target=_read_bounded_stream,
                    args=(proc.stdout, out_limit, out_exc, out_chunks, _kill_pg),
                    daemon=True,
                )
                t_err = threading.Thread(
                    target=_read_bounded_stream,
                    args=(proc.stderr, err_limit, err_exc, err_chunks, _kill_pg),
                    daemon=True,
                )
                t_res.start()
                t_out.start()
                t_err.start()

                try:
                    assert proc.stdin is not None
                    proc.stdin.write(payload)
                    proc.stdin.close()
                except (BrokenPipeError, OSError):
                    pass

                try:
                    rc = proc.wait(timeout=timeout_s)
                except subprocess.TimeoutExpired:
                    timed_out = True
                    _kill_pg()
                    rc = proc.wait(timeout=2.0)

                t_res.join(timeout=2.0)
                t_out.join(timeout=2.0)
                t_err.join(timeout=2.0)
        finally:
            if host_w_fd >= 0:
                os.close(host_w_fd)
            if host_r_fd >= 0:
                os.close(host_r_fd)

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        stdout = b"".join(out_chunks).decode("utf-8", errors="replace")
        stderr = b"".join(err_chunks).decode("utf-8", errors="replace")

        if timed_out:
            return SandboxResult(False, None, "", "", elapsed_ms, st.backend, error=f"timeout_exceeded:{timeout_s}s")
        if out_exc[0]:
            return SandboxResult(False, None, stdout[:1024], stderr[:1024], elapsed_ms, st.backend, error=f"output_bytes_exceeded:{max_output_bytes}")
        if err_exc[0]:
            return SandboxResult(False, None, stdout[:1024], stderr[:1024], elapsed_ms, st.backend, error=f"stderr_bytes_exceeded:{max_output_bytes}")
        if res_exc[0]:
            return SandboxResult(False, None, stdout[:1024], stderr[:1024], elapsed_ms, st.backend, error=f"result_bytes_exceeded:{max_output_bytes}")

        if rc != 0:
            err_msg = stderr.strip() or f"exit_code:{rc}"
            return SandboxResult(False, None, stdout[:4096], stderr[:4096], elapsed_ms, st.backend, error=err_msg[:2000])

        json_blob = b"".join(res_chunks).decode("utf-8", errors="replace").strip()
        if not json_blob:
            return SandboxResult(False, None, stdout[:4096], stderr[:4096], elapsed_ms, st.backend, error="missing_result_pipe_payload")
        try:
            parsed = json.loads(json_blob)
        except json.JSONDecodeError as exc:
            return SandboxResult(False, None, stdout[:4096], stderr[:4096], elapsed_ms, st.backend, error=f"invalid_json_output:{exc}")

        return SandboxResult(True, parsed, stdout[:4096], stderr[:4096], elapsed_ms, st.backend)
