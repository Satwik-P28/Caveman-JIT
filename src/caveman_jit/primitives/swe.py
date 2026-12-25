"""Trusted L0 software engineering primitives (clean-room stdlib implementation)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..ir.types import CJIRType
from ..sandbox.capabilities import SafePathResolver
from .base import PrimitiveLibrary, PrimitiveSpec

MAX_WORKSPACE_FILE_BYTES = 2 * 1024 * 1024


def _read_bytes_nofollow(path: Path, max_bytes: int = MAX_WORKSPACE_FILE_BYTES) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing non-regular file: {path.name}")
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > max_bytes:
                raise ValueError(f"File exceeds {max_bytes} byte safety limit: {path.name}")
            chunks.append(buf)
        return b"".join(chunks)
    finally:
        os.close(fd)


def _read_text_nofollow(
    path: Path,
    *,
    max_bytes: int = MAX_WORKSPACE_FILE_BYTES,
    errors: str = "replace",
) -> str:
    return _read_bytes_nofollow(path, max_bytes=max_bytes).decode("utf-8", errors=errors)


_IGNORE_DIRS = frozenset(
    {".git", ".cjit", "__pycache__", ".pytest_cache", ".mypy_cache", "node_modules", ".venv", "venv", "dist", "build"}
)

_EXT_LANG = {
    ".py": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".rs": "rust",
    ".go": "go",
    ".md": "markdown",
    ".json": "json",
    ".toml": "toml",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".csv": "csv",
    ".sh": "shell",
}

_REGEX_SYMBOLS = {
    "javascript": re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function\s+(\w+)|class\s+(\w+)|const\s+(\w+)\s*=\s*(?:async\s*)?\()"),
    "typescript": re.compile(r"^\s*(?:export\s+)?(?:async\s+)?(?:function\s+(\w+)|class\s+(\w+)|interface\s+(\w+)|type\s+(\w+)\s*=)"),
    "rust": re.compile(r"^\s*(?:pub\s+)?(?:async\s+)?(?:fn\s+(\w+)|struct\s+(\w+)|enum\s+(\w+)|trait\s+(\w+))"),
    "go": re.compile(r"^\s*(?:func\s+(?:\([^)]+\)\s*)?(\w+)|type\s+(\w+)\s+(?:struct|interface))"),
}


def _iter_workspace_files(
    root: Path,
    extensions: list[str] | None = None,
    max_files: int = 2000,
    max_file_bytes: int = MAX_WORKSPACE_FILE_BYTES,
) -> list[Path]:
    ext_set = {e if e.startswith(".") else f".{e}" for e in extensions} if extensions else None
    results: list[Path] = []
    for cur_dir, dirs, files in os.walk(root, topdown=True, followlinks=False):
        cur_path = Path(cur_dir)
        dirs[:] = sorted(
            d for d in dirs if d not in _IGNORE_DIRS and not (cur_path / d).is_symlink()
        )
        for fname in sorted(files):
            if len(results) >= max_files:
                return results
            p = cur_path / fname
            if p.is_symlink():
                continue
            if ext_set is not None and p.suffix not in ext_set:
                continue
            try:
                st = os.lstat(p)
                if not stat.S_ISREG(st.st_mode) or st.st_size > max_file_bytes:
                    continue
            except OSError:
                continue
            results.append(p)
    return results


def repo_inventory(
    workspace_root: str = ".",
    extensions: list[str] | None = None,
    max_files: int = 2000,
) -> dict[str, Any]:
    """Produce compact file inventory, language LOC breakdown, and content fingerprint."""
    resolver = SafePathResolver(workspace_root)
    files = _iter_workspace_files(resolver.root, extensions=extensions, max_files=max_files)
    lang_files: dict[str, int] = defaultdict(int)
    lang_loc: dict[str, int] = defaultdict(int)
    h = hashlib.sha256()
    entries: list[dict[str, Any]] = []
    for f in files:
        rel = str(f.relative_to(resolver.root))
        try:
            raw = _read_bytes_nofollow(f)
        except (OSError, ValueError):
            continue
        digest = hashlib.sha256(raw).hexdigest()[:12]
        h.update(f"{rel}:{digest}\n".encode("utf-8"))
        loc = raw.count(b"\n") + (1 if raw and not raw.endswith(b"\n") else 0)
        lang = _EXT_LANG.get(f.suffix, "other")
        lang_files[lang] += 1
        lang_loc[lang] += loc
        entries.append({"path": rel, "lang": lang, "loc": loc, "hash": digest})
    return {
        "file_count": len(entries),
        "total_loc": sum(lang_loc.values()),
        "fingerprint": f"sha256:{h.hexdigest()[:16]}",
        "by_language": {
            k: {"files": lang_files[k], "loc": lang_loc[k]}
            for k in sorted(lang_files)
        },
        "files": entries[:200],
        "truncated": len(entries) > 200,
    }


def _extract_python_symbols(path: Path, rel: str) -> list[dict[str, Any]]:
    src = _read_text_nofollow(path, errors="replace")
    tree = ast.parse(src, filename=rel)
    symbols: list[dict[str, Any]] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            args = [a.arg for a in node.args.args]
            symbols.append({
                "file": rel,
                "kind": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                "name": node.name,
                "signature": f"({', '.join(args)})",
                "line_start": node.lineno,
                "line_end": getattr(node, "end_lineno", node.lineno),
            })
        elif isinstance(node, ast.ClassDef):
            methods = [
                n.name for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            ]
            symbols.append({
                "file": rel,
                "kind": "class",
                "name": node.name,
                "methods": methods,
                "line_start": node.lineno,
                "line_end": getattr(node, "end_lineno", node.lineno),
            })
    return symbols


def symbol_extract(
    workspace_root: str = ".",
    paths: list[str] | None = None,
) -> dict[str, Any]:
    """Extract classes, functions, signatures, and line ranges (AST for Python, regex fallback for JS/TS/Rust/Go)."""
    resolver = SafePathResolver(workspace_root)
    targets = (
        [resolver.resolve(p, must_exist=True) for p in paths]
        if paths
        else _iter_workspace_files(resolver.root, extensions=[".py", ".js", ".ts", ".tsx", ".rs", ".go"], max_files=500)
    )
    symbols: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for f in targets:
        rel = str(f.relative_to(resolver.root))
        if f.suffix == ".py":
            try:
                symbols.extend(_extract_python_symbols(f, rel))
            except SyntaxError as exc:
                errors.append({"file": rel, "error": f"SyntaxError:{exc.lineno}"})
        else:
            lang = _EXT_LANG.get(f.suffix)
            pat = _REGEX_SYMBOLS.get(lang or "")
            if pat is not None:
                for lineno, line in enumerate(_read_text_nofollow(f, errors="replace").splitlines(), 1):
                    m = pat.search(line)
                    if m:
                        name = next((g for g in m.groups() if g), "")
                        symbols.append({"file": rel, "kind": "symbol", "name": name, "line_start": lineno, "line_end": lineno})
    return {"symbol_count": len(symbols), "symbols": symbols, "errors": errors}


def ast_query(
    workspace_root: str = ".",
    query: str = "dangerous_calls",
    paths: list[str] | None = None,
) -> dict[str, Any]:
    """Run structural Python AST queries: dangerous_calls, bare_except, decorators, complexity."""
    resolver = SafePathResolver(workspace_root)
    targets = (
        [resolver.resolve(p, must_exist=True) for p in paths]
        if paths
        else _iter_workspace_files(resolver.root, extensions=[".py"], max_files=500)
    )
    findings: list[dict[str, Any]] = []
    dangerous_names = {"eval", "exec", "compile", "__import__"}

    for f in targets:
        if f.suffix != ".py":
            continue
        rel = str(f.relative_to(resolver.root))
        try:
            tree = ast.parse(_read_text_nofollow(f, errors="replace"), filename=rel)
        except SyntaxError as exc:
            findings.append({"file": rel, "line": exc.lineno or 0, "kind": "syntax_error", "detail": str(exc.msg)})
            continue

        if query == "dangerous_calls":
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id in dangerous_names:
                        findings.append({"file": rel, "line": node.lineno, "kind": "dangerous_call", "detail": node.func.id})
                    elif isinstance(node.func, ast.Attribute) and node.func.attr in {"Popen", "run", "call", "system"}:
                        for kw in node.keywords:
                            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                findings.append({"file": rel, "line": node.lineno, "kind": "shell_true", "detail": node.func.attr})
        elif query == "bare_except":
            for node in ast.walk(tree):
                if isinstance(node, ast.ExceptHandler) and node.type is None:
                    findings.append({"file": rel, "line": node.lineno, "kind": "bare_except", "detail": "except:"})
        elif query == "decorators":
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    for dec in node.decorator_list:
                        findings.append({"file": rel, "line": dec.lineno, "kind": "decorator", "detail": f"{node.name}:{ast.unparse(dec)}"})
        elif query == "complexity":
            branch_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler, ast.With, ast.IfExp)
            for node in ast.walk(tree):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    cc = 1 + sum(1 for sub in ast.walk(node) if isinstance(sub, branch_types))
                    findings.append({"file": rel, "line": node.lineno, "kind": "complexity", "detail": node.name, "value": cc})
        else:
            raise ValueError(f"Unsupported ast_query: {query!r}")
    return {"query": query, "finding_count": len(findings), "findings": findings}


def _module_name_for(rel_path: str) -> str:
    p = rel_path.replace("\\", "/")
    if p.startswith("src/"):
        p = p[4:]
    if p.endswith("/__init__.py"):
        p = p[:-12]
    elif p.endswith(".py"):
        p = p[:-3]
    return p.replace("/", ".")


def _tarjan_cycles(nodes: list[str], adj: dict[str, list[str]]) -> list[list[str]]:
    index_counter = [0]
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    cycles: list[list[str]] = []

    def strongconnect(v: str) -> None:
        indices[v] = low[v] = index_counter[0]
        index_counter[0] += 1
        stack.append(v)
        on_stack.add(v)
        for w in adj.get(v, ()):
            if w not in indices:
                strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], indices[w])
        if low[v] == indices[v]:
            scc = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == v:
                    break
            if len(scc) > 1 or (len(scc) == 1 and scc[0] in adj.get(scc[0], ())):
                cycles.append(sorted(scc))

    for n in sorted(nodes):
        if n not in indices:
            strongconnect(n)
    return cycles


def import_dep_graph(workspace_root: str = ".") -> dict[str, Any]:
    """Compute internal Python module dependency DAG and detect import cycles via Tarjan SCC."""
    resolver = SafePathResolver(workspace_root)
    py_files = _iter_workspace_files(resolver.root, extensions=[".py"], max_files=1000)
    mod_to_file: dict[str, str] = {}
    for f in py_files:
        rel = str(f.relative_to(resolver.root))
        mod_to_file[_module_name_for(rel)] = rel

    adj: dict[str, list[str]] = {m: [] for m in sorted(mod_to_file)}
    rev: dict[str, list[str]] = {m: [] for m in sorted(mod_to_file)}
    for mod, rel in sorted(mod_to_file.items()):
        f = resolver.root / rel
        try:
            tree = ast.parse(_read_text_nofollow(f, errors="replace"), filename=rel)
        except SyntaxError:
            continue
        seen_deps: set[str] = set()
        pkg_parts = mod.split(".") if rel.endswith("/__init__.py") else mod.split(".")[:-1]
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in mod_to_file and alias.name != mod:
                        seen_deps.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                base_parts = list(pkg_parts)
                if node.level > 0:
                    trim = node.level - 1
                    base_parts = base_parts[:-trim] if trim > 0 else base_parts
                    target_mod = ".".join(p for p in base_parts + ([node.module] if node.module else []) if p)
                else:
                    target_mod = node.module or ""
                if target_mod in mod_to_file and target_mod != mod:
                    seen_deps.add(target_mod)
                for alias in node.names:
                    sub = f"{target_mod}.{alias.name}" if target_mod else alias.name
                    if sub in mod_to_file and sub != mod:
                        seen_deps.add(sub)
        adj[mod] = sorted(seen_deps)
        for d in seen_deps:
            rev[d].append(mod)

    cycles = _tarjan_cycles(list(adj.keys()), adj)
    return {
        "module_count": len(adj),
        "edge_count": sum(len(v) for v in adj.values()),
        "cycles": cycles,
        "modules": mod_to_file,
        "edges": adj,
        "reverse_edges": {k: sorted(v) for k, v in rev.items()},
    }


def change_impact(
    changed_files: list[str],
    workspace_root: str = ".",
) -> dict[str, Any]:
    """Compute transitive reverse-dependency impact set and affected test files."""
    graph = import_dep_graph(workspace_root=workspace_root)
    file_to_mod = {v: k for k, v in graph["modules"].items()}
    rev = graph["reverse_edges"]
    seed_mods = {file_to_mod[p] for p in changed_files if p in file_to_mod}
    impacted: set[str] = set(seed_mods)
    queue = list(seed_mods)
    while queue:
        cur = queue.pop()
        for parent in rev.get(cur, ()):
            if parent not in impacted:
                impacted.add(parent)
                queue.append(parent)
    impacted_files = sorted(graph["modules"][m] for m in impacted if m in graph["modules"])
    affected_tests = [p for p in impacted_files if "test_" in Path(p).name or Path(p).name.endswith("_test.py")]
    return {
        "changed_files": list(changed_files),
        "impacted_modules": sorted(impacted),
        "impacted_files": impacted_files,
        "affected_tests": affected_tests,
    }


def duplicate_detect(
    workspace_root: str = ".",
    min_lines: int = 4,
) -> dict[str, Any]:
    """Detect duplicate normalized code blocks across Python files using SHA-256 shingles."""
    resolver = SafePathResolver(workspace_root)
    py_files = _iter_workspace_files(resolver.root, extensions=[".py"], max_files=500)
    buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for f in py_files:
        rel = str(f.relative_to(resolver.root))
        lines = [ln.strip() for ln in _read_text_nofollow(f, errors="replace").splitlines()]
        clean = [(i + 1, ln) for i, ln in enumerate(lines) if ln and not ln.startswith("#")]
        for i in range(0, len(clean) - min_lines + 1):
            window = clean[i : i + min_lines]
            norm = "\n".join(w[1] for w in window)
            if len(norm) < 60:
                continue
            digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:12]
            buckets[digest].append({"file": rel, "line": window[0][0], "preview": window[0][1][:80]})
    dups = [
        {"hash": h, "occurrences": occ}
        for h, occ in buckets.items()
        if len(occ) > 1
    ]
    dups.sort(key=lambda d: (-len(d["occurrences"]), d["hash"]))
    return {"duplicate_groups": len(dups), "groups": dups[:50]}


def test_discover(workspace_root: str = ".") -> dict[str, Any]:
    """Discover Python test files and test functions deterministically."""
    resolver = SafePathResolver(workspace_root)
    files = _iter_workspace_files(resolver.root, extensions=[".py"], max_files=1000)
    tests: list[dict[str, Any]] = []
    for f in files:
        if not (f.name.startswith("test_") or f.name.endswith("_test.py")):
            continue
        rel = str(f.relative_to(resolver.root))
        try:
            tree = ast.parse(_read_text_nofollow(f, errors="replace"), filename=rel)
        except SyntaxError:
            continue
        cases: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                cases.append(node.name)
            elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                for m in node.body:
                    if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test_"):
                        cases.append(f"{node.name}.{m.name}")
        tests.append({"file": rel, "count": len(cases), "cases": cases})
    return {
        "test_files": len(tests),
        "test_cases": sum(t["count"] for t in tests),
        "files": tests,
    }


def config_validate(path: str, workspace_root: str = ".") -> dict[str, Any]:
    """Validate JSON or TOML configuration syntax and basic top-level schema."""
    resolver = SafePathResolver(workspace_root)
    target = resolver.resolve(path, must_exist=True)
    text = _read_text_nofollow(target, errors="strict")
    if target.suffix == ".json":
        obj = json.loads(text)
        return {"valid": True, "format": "json", "top_keys": sorted(obj.keys()) if isinstance(obj, dict) else []}
    if target.suffix == ".toml":
        obj = tomllib.loads(text)
        return {"valid": True, "format": "toml", "top_keys": sorted(obj.keys())}
    raise ValueError(f"Unsupported config format: {target.suffix!r} (supported: .json, .toml)")


def _rg_structured_search(
    root: Path,
    resolver: SafePathResolver,
    pattern: str,
    extensions: list[str] | None,
    max_hits: int,
    ignore_case: bool,
) -> dict[str, Any] | None:
    rg_bin = shutil.which("rg")
    if not rg_bin:
        return None
    cmd = [
        rg_bin,
        "--json",
        "--no-config",
        "--no-ignore",
        "--hidden",
        "--no-follow",
        "--max-filesize",
        str(MAX_WORKSPACE_FILE_BYTES),
        "-m",
        str(max_hits + 1),
    ]
    if ignore_case:
        cmd.append("-i")
    if extensions:
        for ext in extensions:
            norm = ext if ext.startswith(".") else f".{ext}"
            cmd.extend(["--glob", f"*{norm}"])
    for d in sorted(_IGNORE_DIRS):
        cmd.extend(["--glob", f"!{d}/**", "--glob", f"!**/{d}/**"])
    cmd.extend(["-e", pattern, "--", "."])

    hits: list[dict[str, Any]] = []
    truncated = False
    proc = subprocess.Popen(
        cmd,
        cwd=str(root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    try:
        assert proc.stdout is not None
        for raw_line in proc.stdout:
            if not raw_line.strip():
                continue
            try:
                ev = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") != "match":
                continue
            data = ev.get("data", {})
            path_obj = data.get("path", {})
            rel = path_obj.get("text")
            if not rel:
                continue
            if rel.startswith("./"):
                rel = rel[2:]
            lines_obj = data.get("lines", {})
            line_text = lines_obj.get("text")
            if line_text is None:
                # Non-UTF-8 bytes output from rg -> skip identically to UnicodeDecodeError
                continue
            if any(part in _IGNORE_DIRS for part in Path(rel).parts[:-1]):
                continue
            try:
                resolved = resolver.resolve(rel, must_exist=True)
                rel = str(resolved.relative_to(root))
            except Exception:
                continue
            if len(hits) >= max_hits:
                truncated = True
                proc.terminate()
                break
            hits.append(
                {
                    "file": rel,
                    "line": int(data.get("line_number", 0)),
                    "text": line_text.rstrip("\r\n")[:200],
                }
            )
    finally:
        try:
            rc = proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=1.0)
            rc = -9

    # rc==2 in rg indicates regex engine mismatch (e.g. lookahead) or I/O error -> fall back cleanly
    if not truncated and rc not in (0, 1):
        return None
    hits.sort(key=lambda h: (h["file"], h["line"]))
    return {
        "pattern": pattern,
        "hit_count": len(hits),
        "truncated": truncated,
        "hits": hits,
        "backend": "rg",
    }


def structured_search(
    pattern: str,
    workspace_root: str = ".",
    extensions: list[str] | None = None,
    max_hits: int = 50,
    ignore_case: bool = False,
) -> dict[str, Any]:
    """Bounded regex search returning exact file:line matches inside workspace."""
    if len(pattern) > 512:
        raise ValueError("Regex pattern exceeds 512 char safety limit")
    max_hits = max(1, min(500, int(max_hits)))
    resolver = SafePathResolver(workspace_root)
    flags = re.IGNORECASE if ignore_case else 0
    rx = re.compile(pattern, flags)

    rg_res = _rg_structured_search(
        resolver.root,
        resolver,
        pattern,
        extensions=extensions,
        max_hits=max_hits,
        ignore_case=ignore_case,
    )
    if rg_res is not None:
        return rg_res

    files = _iter_workspace_files(resolver.root, extensions=extensions, max_files=50_000)
    hits: list[dict[str, Any]] = []
    truncated = False
    for f in files:
        if len(hits) >= max_hits:
            truncated = True
            break
        rel = str(f.relative_to(resolver.root))
        try:
            content = _read_text_nofollow(f, errors="strict")
        except (UnicodeDecodeError, OSError, ValueError):
            continue
        for lineno, line in enumerate(content.splitlines(), 1):
            if rx.search(line):
                hits.append({"file": rel, "line": lineno, "text": line[:200]})
                if len(hits) >= max_hits:
                    truncated = True
                    break
    return {
        "pattern": pattern,
        "hit_count": len(hits),
        "truncated": truncated,
        "hits": hits,
        "backend": "python",
    }


def diff_regression(
    baseline: dict[str, float],
    candidate: dict[str, float],
    tolerance: float = 0.0,
    higher_is_better: bool = True,
) -> dict[str, Any]:
    """Compare structured metric dictionaries and flag regressions beyond tolerance."""
    regressions: list[dict[str, Any]] = []
    improvements: list[dict[str, Any]] = []
    deltas: dict[str, float] = {}
    for key in sorted(set(baseline) & set(candidate)):
        d = float(candidate[key]) - float(baseline[key])
        deltas[key] = d
        if higher_is_better:
            if d < -tolerance:
                regressions.append({"metric": key, "baseline": baseline[key], "candidate": candidate[key], "delta": d})
            elif d > tolerance:
                improvements.append({"metric": key, "baseline": baseline[key], "candidate": candidate[key], "delta": d})
        else:
            if d > tolerance:
                regressions.append({"metric": key, "baseline": baseline[key], "candidate": candidate[key], "delta": d})
            elif d < -tolerance:
                improvements.append({"metric": key, "baseline": baseline[key], "candidate": candidate[key], "delta": d})
    return {
        "passed": len(regressions) == 0,
        "regressions": regressions,
        "improvements": improvements,
        "deltas": deltas,
    }


def register_swe_primitives(lib: PrimitiveLibrary) -> None:
    specs = [
        PrimitiveSpec("swe.repo_inventory", "swe", "Inventory workspace files, LOC, language breakdown, and content fingerprint.",
                      {"extensions": CJIRType("list", nullable=True), "max_files": CJIRType("int", min_val=1)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), repo_inventory, tags=("repo", "inventory", "map")),
        PrimitiveSpec("swe.symbol_extract", "swe", "Extract classes, functions, signatures, and line ranges.",
                      {"paths": CJIRType("list", nullable=True)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), symbol_extract, tags=("ast", "symbols", "code")),
        PrimitiveSpec("swe.ast_query", "swe", "Structural Python AST queries (dangerous_calls, bare_except, decorators, complexity).",
                      {"query": CJIRType("str"), "paths": CJIRType("list", nullable=True)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), ast_query, tags=("ast", "static-analysis", "security")),
        PrimitiveSpec("swe.import_dep_graph", "swe", "Internal Python module dependency graph and Tarjan cycle detection.",
                      {}, CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), import_dep_graph, tags=("dependencies", "graph", "cycles")),
        PrimitiveSpec("swe.change_impact", "swe", "Transitive reverse-dependency impact set and affected tests for changed files.",
                      {"changed_files": CJIRType("list")},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), change_impact, tags=("impact", "diff", "tests")),
        PrimitiveSpec("swe.duplicate_detect", "swe", "Detect duplicate normalized code blocks across Python files.",
                      {"min_lines": CJIRType("int", min_val=2)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), duplicate_detect, tags=("duplicate", "audit")),
        PrimitiveSpec("swe.test_discover", "swe", "Discover Python test files and test cases.",
                      {}, CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), test_discover, tags=("tests", "discover")),
        PrimitiveSpec("swe.config_validate", "swe", "Validate JSON or TOML configuration syntax.",
                      {"path": CJIRType("path", under_workspace=True, non_empty=True)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), config_validate, tags=("config", "json", "toml")),
        PrimitiveSpec("swe.structured_search", "swe", "Bounded regex search inside workspace returning compact hits.",
                      {"pattern": CJIRType("str", non_empty=True), "max_hits": CJIRType("int", min_val=1)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), structured_search, tags=("search", "regex")),
        PrimitiveSpec("swe.diff_regression", "swe", "Compare metric dictionaries and flag regressions beyond tolerance.",
                      {"baseline": CJIRType("dict"), "candidate": CJIRType("dict"), "tolerance": CJIRType("float", min_val=0.0)},
                      CJIRType("dict"), ("PURE",), ("PURE",), diff_regression, tags=("regression", "compare", "diff")),
    ]
    for s in specs:
        lib.register(s)
