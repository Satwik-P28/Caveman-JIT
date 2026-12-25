"""Trusted L0 scientific computing primitives (pure stdlib, safe AST math evaluator)."""

from __future__ import annotations

import ast
import csv
import hashlib
import itertools
import json
import math
import operator
import random
from fractions import Fraction
from pathlib import Path
from typing import Any

from ..ir.types import CJIRType
from ..sandbox.capabilities import SafePathResolver
from .base import PrimitiveLibrary, PrimitiveSpec

try:
    import numpy as _np
except Exception:  # pragma: no cover - pure stdlib fallback
    _np = None  # type: ignore[assignment]

_SAFE_BINOPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_SAFE_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg, ast.Not: operator.not_}
_SAFE_CMPS = {
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}
_SAFE_FUNCS = {
    "abs": abs,
    "min": min,
    "max": max,
    "round": round,
    "sqrt": math.sqrt,
    "log": math.log,
    "exp": math.exp,
    "sin": math.sin,
    "cos": math.cos,
    "pi": math.pi,
}


def _is_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def _check_node_budget(tree: ast.AST, max_nodes: int = 256, max_depth: int = 32) -> None:
    count = 0
    stack: list[tuple[ast.AST, int]] = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        count += 1
        if count > max_nodes:
            raise ValueError(f"Expression exceeds max AST nodes ({max_nodes})")
        if depth > max_depth:
            raise ValueError(f"Expression exceeds max AST depth ({max_depth})")
        for child in ast.iter_child_nodes(node):
            stack.append((child, depth + 1))


def _compile_safe_expr(expr: str) -> ast.Expression:
    if len(expr) > 2048:
        raise ValueError("Expression exceeds 2048 character limit")
    tree = ast.parse(expr, mode="eval")
    _check_node_budget(tree, max_nodes=256, max_depth=32)
    return tree


def _eval_compiled(tree: ast.Expression, env: dict[str, Any]) -> Any:
    """Evaluate a pre-parsed and budget-checked pure arithmetic/comparison AST."""
    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float, bool)):
            if isinstance(node.value, float) and not math.isfinite(node.value):
                raise ValueError("Non-finite float constant disallowed")
            return node.value
        if isinstance(node, ast.Name):
            if node.id in env:
                return env[node.id]
            if node.id in _SAFE_FUNCS and isinstance(_SAFE_FUNCS[node.id], (int, float)):
                return _SAFE_FUNCS[node.id]
            raise ValueError(f"Unknown variable {node.id!r}")
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            left = _eval(node.left)
            right = _eval(node.right)
            if not (_is_num(left) and _is_num(right)):
                raise ValueError("Arithmetic operators require non-bool numeric operands")
            if isinstance(node.op, ast.Pow):
                if abs(float(right)) > 100.0:
                    raise ValueError("Exponent exceeds safe limit 100")
                if left != 0 and abs(float(right)) * math.log2(max(1.0, abs(float(left)))) > 1024.0:
                    raise ValueError("Power result exceeds 1024-bit magnitude limit")
            elif isinstance(node.op, ast.Mult):
                if isinstance(left, int) and isinstance(right, int) and left.bit_length() + right.bit_length() > 1024:
                    raise ValueError("Multiplication result exceeds 1024-bit magnitude limit")
            res = _SAFE_BINOPS[type(node.op)](left, right)
            if isinstance(res, int) and res.bit_length() > 1024:
                raise ValueError("Integer result exceeds 1024-bit magnitude limit")
            if isinstance(res, float) and not math.isfinite(res):
                raise ValueError("Non-finite numeric result")
            return res
        if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_UNARY:
            operand = _eval(node.operand)
            if isinstance(node.op, (ast.UAdd, ast.USub)) and not _is_num(operand):
                raise ValueError("Unary numeric operator requires non-bool number")
            return _SAFE_UNARY[type(node.op)](operand)
        if isinstance(node, ast.BoolOp):
            if isinstance(node.op, ast.And):
                for v in node.values:
                    if not _eval(v):
                        return False
                return True
            for v in node.values:
                if _eval(v):
                    return True
            return False
        if isinstance(node, ast.Compare):
            left = _eval(node.left)
            for op, comp in zip(node.ops, node.comparators):
                if type(op) not in _SAFE_CMPS:
                    raise ValueError(f"Unsupported comparison operator {type(op).__name__}")
                right = _eval(comp)
                if not _SAFE_CMPS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.keywords:
                raise ValueError("Keyword arguments not supported in safe_eval_expr")
            if any(isinstance(a, ast.Starred) for a in node.args):
                raise ValueError("Starred arguments not supported in safe_eval_expr")
            fn = _SAFE_FUNCS.get(node.func.id)
            if not callable(fn):
                raise ValueError(f"Disallowed function {node.func.id!r}")
            args = [_eval(a) for a in node.args]
            return fn(*args)
        raise ValueError(f"Disallowed AST node in safe expression: {type(node).__name__}")

    return _eval(tree)


def safe_eval_expr(expr: str, env: dict[str, Any]) -> Any:
    """Safely evaluate a pure arithmetic/comparison AST expression without Python eval()."""
    return _eval_compiled(_compile_safe_expr(expr), env)


def _eval_numpy_grid(tree: ast.Expression, vec_env: dict[str, Any]) -> Any | None:
    """Evaluate a budget-checked pure arithmetic AST over vectorized 1D NumPy arrays."""
    if _np is None:
        return None
    sample_arr = next(iter(vec_env.values()), None)
    if sample_arr is None:
        return None
    n_pts = int(sample_arr.shape[0])

    np_binops = {
        ast.Add: _np.add,
        ast.Sub: _np.subtract,
        ast.Mult: _np.multiply,
        ast.Div: _np.true_divide,
        ast.FloorDiv: _np.floor_divide,
        ast.Mod: _np.mod,
    }
    np_funcs = {
        "abs": _np.abs,
        "sqrt": _np.sqrt,
        "log": _np.log,
        "exp": _np.exp,
        "sin": _np.sin,
        "cos": _np.cos,
    }

    class _Fallback(Exception):
        pass

    def _run_ast(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _run_ast(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            if isinstance(node.value, float) and not math.isfinite(node.value):
                raise ValueError("Non-finite float constant disallowed")
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id in vec_env:
                return vec_env[node.id]
            if node.id in _SAFE_FUNCS and isinstance(_SAFE_FUNCS[node.id], (int, float)):
                return float(_SAFE_FUNCS[node.id])
            raise ValueError(f"Unknown variable {node.id!r}")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            operand = _run_ast(node.operand)
            return +operand if isinstance(node.op, ast.UAdd) else -operand
        if isinstance(node, ast.BinOp):
            left = _run_ast(node.left)
            right = _run_ast(node.right)
            if isinstance(node.op, ast.Pow):
                l_arr = _np.broadcast_to(_np.asarray(left, dtype=_np.float64), (n_pts,))
                r_arr = _np.broadcast_to(_np.asarray(right, dtype=_np.float64), (n_pts,))
                if _np.any(_np.abs(r_arr) > 100.0):
                    raise ValueError("Exponent exceeds safe limit 100")
                nz = l_arr != 0.0
                if _np.any(nz & (_np.abs(r_arr) * _np.log2(_np.maximum(1.0, _np.abs(l_arr))) > 1024.0)):
                    raise ValueError("Power result exceeds 1024-bit magnitude limit")
                out = _np.power(l_arr, r_arr)
                if not bool(_np.all(_np.isfinite(out))):
                    raise ValueError("Non-finite numeric result")
                return out
            if type(node.op) in np_binops:
                out = np_binops[type(node.op)](left, right)
                if isinstance(out, _np.ndarray) and not bool(_np.all(_np.isfinite(out))):
                    raise ValueError("Non-finite numeric result")
                return out
            raise _Fallback()
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.keywords or any(isinstance(a, ast.Starred) for a in node.args):
                raise ValueError("Keyword/starred arguments not supported")
            fn_name = node.func.id
            if fn_name in np_funcs and len(node.args) == 1:
                arg = _run_ast(node.args[0])
                out = np_funcs[fn_name](arg)
                if isinstance(out, _np.ndarray) and not bool(_np.all(_np.isfinite(out))):
                    raise ValueError("Non-finite numeric result")
                return out
            if fn_name in ("min", "max") and len(node.args) >= 2:
                vals = [_run_ast(a) for a in node.args]
                acc = vals[0]
                op = _np.minimum if fn_name == "min" else _np.maximum
                for v in vals[1:]:
                    acc = op(acc, v)
                return acc
            raise _Fallback()
        raise _Fallback()

    try:
        with _np.errstate(divide="raise", over="raise", invalid="raise"):
            out = _run_ast(tree)
            arr = _np.broadcast_to(_np.asarray(out, dtype=_np.float64), (n_pts,))
            if not bool(_np.all(_np.isfinite(arr))):
                raise ValueError("Non-finite numeric result")
            return arr
    except _Fallback:
        return None
    except FloatingPointError as exc:
        raise ValueError(f"Non-finite or invalid vectorized numeric operation: {exc}") from exc


HARD_MAX_SWEEP_POINTS = 1_000_000


def param_sweep(
    expr: str,
    grid: dict[str, list[float | int]],
    max_points: int = 10_000,
) -> dict[str, Any]:
    """Deterministic grid sweep over a pre-compiled pure arithmetic AST expression."""
    if isinstance(max_points, bool) or not isinstance(max_points, int) or max_points < 1 or max_points > HARD_MAX_SWEEP_POINTS:
        raise ValueError(f"max_points must be in [1, {HARD_MAX_SWEEP_POINTS}] (got {max_points!r})")
    compiled = _compile_safe_expr(expr)
    keys = sorted(grid.keys())
    total = 1
    for k in keys:
        total *= len(grid[k])
    if total > max_points or total > HARD_MAX_SWEEP_POINTS:
        raise ValueError(f"Grid size {total} exceeds max_points={min(max_points, HARD_MAX_SWEEP_POINTS)}")
    if total == 0:
        return {"expr": expr, "count": 0, "min": None, "max": None, "results": [], "truncated": False}

    # Fast NumPy vectorized path for grids >= 16 points
    if _np is not None and total >= 16 and keys:
        # Validate non-bool scalar inputs up front
        axes = []
        for k in keys:
            col = grid[k]
            if any(not _is_num(v) for v in col):
                raise ValueError("Arithmetic operators require non-bool numeric operands")
            axes.append(_np.asarray(col, dtype=_np.float64))
        mesh = _np.meshgrid(*axes, indexing="ij")
        vec_env = {k: m.ravel() for k, m in zip(keys, mesh)}
        arr = _eval_numpy_grid(compiled, vec_env)
        if arr is not None:
            rows = [
                {**dict(zip(keys, combo)), "value": float(arr[idx])}
                for idx, combo in enumerate(itertools.islice(itertools.product(*(grid[k] for k in keys)), 200))
            ]
            return {
                "expr": expr,
                "count": total,
                "min": float(_np.min(arr)),
                "max": float(_np.max(arr)),
                "results": rows,
                "truncated": total > 200,
                "backend": "numpy_vectorized",
            }

    rows: list[dict[str, Any]] = []
    min_val: float | None = None
    max_val: float | None = None
    for idx, combo in enumerate(itertools.product(*(grid[k] for k in keys))):
        env = dict(zip(keys, combo))
        val = float(_eval_compiled(compiled, env))
        if min_val is None or val < min_val:
            min_val = val
        if max_val is None or val > max_val:
            max_val = val
        if idx < 200:
            rows.append({**env, "value": val})
    return {
        "expr": expr,
        "count": total,
        "min": min_val,
        "max": max_val,
        "results": rows,
        "truncated": total > 200,
        "backend": "ast_eval",
    }


def _welford_stats(xs: list[float]) -> dict[str, float]:
    n = 0
    mean = 0.0
    m2 = 0.0
    for x in xs:
        n += 1
        delta = x - mean
        mean += delta / n
        m2 += delta * (x - mean)
    var = m2 / (n - 1) if n > 1 else 0.0
    s = sorted(xs)
    def pct(p: float) -> float:
        idx = (len(s) - 1) * p
        lo = int(math.floor(idx))
        hi = int(math.ceil(idx))
        return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (idx - lo)
    return {
        "n": n,
        "mean": mean,
        "std": math.sqrt(max(0.0, var)),
        "min": s[0],
        "p50": pct(0.50),
        "p95": pct(0.95),
        "p99": pct(0.99),
        "max": s[-1],
    }


def paired_bootstrap_ci(
    diffs: list[float],
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(diffs)
    means: list[float] = []
    for _ in range(n_boot):
        total = 0.0
        for _ in range(n):
            total += diffs[rng.randrange(n)]
        means.append(total / n)
    means.sort()
    lo_idx = max(0, int(math.floor((alpha / 2.0) * (n_boot - 1))))
    hi_idx = min(n_boot - 1, int(math.ceil((1.0 - alpha / 2.0) * (n_boot - 1))))
    return means[lo_idx], means[hi_idx]


def wilcoxon_signed_rank_z(diffs: list[float]) -> dict[str, float]:
    nz = [d for d in diffs if d != 0.0]
    n = len(nz)
    if n == 0:
        return {"n_nonzero": 0, "w_plus": 0.0, "z": 0.0, "p_two_sided": 1.0}
    ordered = sorted(enumerate(nz), key=lambda item: abs(item[1]))
    ranks = [0.0] * n
    tie_corr = 0.0
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs(ordered[j + 1][1]) == abs(ordered[i][1]):
            j += 1
        t_size = j - i + 1
        if t_size > 1:
            tie_corr += (t_size**3 - t_size) / 48.0
        avg_rank = (i + j) / 2.0 + 1.0
        for k in range(i, j + 1):
            ranks[ordered[k][0]] = avg_rank
        i = j + 1
    w_plus = sum(ranks[idx] for idx, d in enumerate(nz) if d > 0)
    mu = n * (n + 1) / 4.0
    var = max(0.0, n * (n + 1) * (2 * n + 1) / 24.0 - tie_corr)
    sigma = math.sqrt(var)
    z = (w_plus - mu) / sigma if sigma > 0 else 0.0
    p = math.erfc(abs(z) / math.sqrt(2.0))
    return {"n_nonzero": n, "w_plus": w_plus, "z": z, "p_two_sided": p, "tie_var_adj": tie_corr}


def exact_stats(
    values: list[float],
    paired_baseline: list[float] | None = None,
    ni_margin: float = -0.02,
    n_boot: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute numerically stable Welford statistics, paired bootstrap CI, Wilcoxon, and TOST noninferiority."""
    if not values:
        raise ValueError("values must be non-empty")
    out: dict[str, Any] = _welford_stats([float(v) for v in values])
    if paired_baseline is not None:
        if len(paired_baseline) != len(values):
            raise ValueError("paired_baseline length must match values")
        diffs = [float(a) - float(b) for a, b in zip(values, paired_baseline)]
        diff_stats = _welford_stats(diffs)
        ci_lo, ci_hi = paired_bootstrap_ci(diffs, n_boot=n_boot, alpha=0.05, seed=seed)
        ci90_lo, ci90_hi = paired_bootstrap_ci(diffs, n_boot=n_boot, alpha=0.10, seed=seed)
        out["paired"] = {
            "mean_diff": diff_stats["mean"],
            "ci95": [ci_lo, ci_hi],
            "ci90": [ci90_lo, ci90_hi],
            "wilcoxon": wilcoxon_signed_rank_z(diffs),
            "one_sided_noninferiority_margin": ni_margin,
            "noninferior_at_alpha_0_05": ci90_lo > ni_margin,
        }
    return out


def exact_rational_solve(
    matrix_a: list[list[str | int | float]],
    vector_b: list[str | int | float],
) -> dict[str, Any]:
    """Solve Ax = b exactly using rational Gaussian elimination (zero float drift)."""
    n = len(matrix_a)
    if n == 0 or len(vector_b) != n or any(len(row) != n for row in matrix_a):
        raise ValueError("matrix_a must be non-empty square matching len(vector_b)")
    aug = [
        [Fraction(str(v)) for v in matrix_a[i]] + [Fraction(str(vector_b[i]))]
        for i in range(n)
    ]
    for col in range(n):
        pivot = next((r for r in range(col, n) if aug[r][col] != 0), None)
        if pivot is None:
            return {"solved": False, "reason": "singular_matrix"}
        aug[col], aug[pivot] = aug[pivot], aug[col]
        piv_val = aug[col][col]
        aug[col] = [x / piv_val for x in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0:
                factor = aug[r][col]
                aug[r] = [aug[r][c] - factor * aug[col][c] for c in range(n + 1)]
    sol = [aug[i][n] for i in range(n)]
    # Exact residual check
    max_res = max(
        abs(sum(Fraction(str(matrix_a[i][j])) * sol[j] for j in range(n)) - Fraction(str(vector_b[i])))
        for i in range(n)
    )
    return {
        "solved": True,
        "exact_solution": [str(x) for x in sol],
        "float_solution": [float(x) for x in sol],
        "exact_max_residual": str(max_res),
    }


def matrix_ops(
    op: str,
    a: list[list[float]],
    b: list[list[float]] | None = None,
) -> dict[str, Any]:
    """Pure-Python deterministic matrix ops: multiply, trace, transpose, frobenius_norm, det."""
    rows_a = len(a)
    cols_a = len(a[0]) if rows_a else 0
    if op == "trace":
        if rows_a != cols_a:
            raise ValueError("trace requires square matrix")
        return {"op": op, "value": sum(float(a[i][i]) for i in range(rows_a))}
    if op == "transpose":
        return {"op": op, "value": [[float(a[r][c]) for r in range(rows_a)] for c in range(cols_a)]}
    if op == "frobenius_norm":
        return {"op": op, "value": math.sqrt(sum(float(x) ** 2 for row in a for x in row))}
    if op == "multiply":
        if b is None or cols_a != len(b):
            raise ValueError("multiply requires compatible matrix b")
        cols_b = len(b[0]) if b else 0
        out = [
            [sum(float(a[i][k]) * float(b[k][j]) for k in range(cols_a)) for j in range(cols_b)]
            for i in range(rows_a)
        ]
        return {"op": op, "value": out}
    if op == "det":
        if rows_a != cols_a:
            raise ValueError("det requires square matrix")
        mat = [[Fraction(str(x)) for x in row] for row in a]
        det_val = Fraction(1)
        for col in range(rows_a):
            piv = next((r for r in range(col, rows_a) if mat[r][col] != 0), None)
            if piv is None:
                return {"op": op, "value": 0.0, "exact": "0"}
            if piv != col:
                mat[col], mat[piv] = mat[piv], mat[col]
                det_val = -det_val
            pv = mat[col][col]
            det_val *= pv
            for r in range(col + 1, rows_a):
                f = mat[r][col] / pv
                for c in range(col, rows_a):
                    mat[r][c] -= f * mat[col][c]
        return {"op": op, "value": float(det_val), "exact": str(det_val)}
    raise ValueError(f"Unsupported matrix op: {op!r}")


def counterexample_search(
    predicate: str,
    ranges: dict[str, list[float]],
    samples: int = 500,
    seed: int = 42,
) -> dict[str, Any]:
    """Bounded deterministic search for an input violating predicate."""
    compiled = _compile_safe_expr(predicate)
    samples = max(0, min(50_000, int(samples)))
    rng = random.Random(seed)
    keys = sorted(ranges.keys())
    if len(keys) > 12:
        raise ValueError(f"Too many variables ({len(keys)} > 12) for corner enumeration")
    # Test boundary corners first
    corners = list(itertools.product(*(ranges[k] for k in keys)))
    for c in corners:
        env = dict(zip(keys, c))
        try:
            if not bool(_eval_compiled(compiled, env)):
                return {"counterexample_found": True, "input": env, "source": "boundary"}
        except ZeroDivisionError:
            return {"counterexample_found": True, "input": env, "source": "division_by_zero"}
    for i in range(samples):
        env = {k: rng.uniform(ranges[k][0], ranges[k][1]) for k in keys}
        try:
            if not bool(_eval_compiled(compiled, env)):
                return {"counterexample_found": True, "input": env, "source": f"sample_{i}"}
        except ZeroDivisionError:
            return {"counterexample_found": True, "input": env, "source": f"division_by_zero_{i}"}
    return {
        "counterexample_found": False,
        "tested": len(corners) + samples,
        "status": "no_counterexample_in_bounded_search",
    }


def dataset_validate(
    path: str,
    workspace_root: str = ".",
    required_columns: list[str] | None = None,
    unique_key: str | None = None,
) -> dict[str, Any]:
    """Validate CSV/JSONL schema, nulls, duplicate keys, and reproducibility hash."""
    resolver = SafePathResolver(workspace_root)
    target = resolver.resolve(path, must_exist=True)
    if target.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("Dataset exceeds 20MB safety limit")
    raw = target.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()[:16]
    if target.suffix == ".csv":
        with target.open("r", encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            cols = list(reader.fieldnames or [])
            rows = list(reader)
    elif target.suffix == ".jsonl":
        rows = [json.loads(line) for line in raw.decode("utf-8").splitlines() if line.strip()]
        cols = sorted({k for r in rows for k in r.keys()})
    else:
        raise ValueError(f"Unsupported dataset format: {target.suffix!r}")
    missing_cols = [c for c in (required_columns or []) if c not in cols]
    null_counts = {c: sum(1 for r in rows if r.get(c) in (None, "")) for c in cols}
    dup_keys = 0
    if unique_key and unique_key in cols:
        seen: set[Any] = set()
        for r in rows:
            k = r.get(unique_key)
            if k in seen:
                dup_keys += 1
            seen.add(k)
    return {
        "valid": len(missing_cols) == 0 and dup_keys == 0,
        "row_count": len(rows),
        "columns": cols,
        "missing_columns": missing_cols,
        "null_counts": null_counts,
        "duplicate_keys": dup_keys,
        "content_hash": f"sha256:{digest}",
    }


def _ast_to_sympy(expr: str, syms: dict[str, Any], sp: Any) -> Any:
    """Safely translate restricted arithmetic AST directly to SymPy (NEVER calls sympify/eval)."""
    if len(expr) > 1024:
        raise ValueError("Symbolic expression exceeds 1024 chars")
    tree = ast.parse(expr, mode="eval")
    _check_node_budget(tree, max_nodes=128, max_depth=24)

    def _conv(n: ast.AST) -> Any:
        if isinstance(n, ast.Expression):
            return _conv(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool):
            if isinstance(n.value, float) and not math.isfinite(n.value):
                raise ValueError("Non-finite float disallowed")
            return sp.Rational(str(n.value)) if isinstance(n.value, int) else sp.Float(n.value)
        if isinstance(n, ast.Name) and n.id in syms:
            return syms[n.id]
        if isinstance(n, ast.UnaryOp):
            if isinstance(n.op, ast.UAdd):
                return _conv(n.operand)
            if isinstance(n.op, ast.USub):
                return -_conv(n.operand)
        if isinstance(n, ast.BinOp):
            if isinstance(n.op, ast.Pow):
                if not (isinstance(n.right, ast.Constant) and isinstance(n.right.value, int) and not isinstance(n.right.value, bool) and abs(n.right.value) <= 64):
                    raise ValueError("Symbolic exponent must be integer constant with |exp| <= 64")
                return _conv(n.left) ** n.right.value
            l, r = _conv(n.left), _conv(n.right)
            if isinstance(n.op, ast.Add):
                return l + r
            if isinstance(n.op, ast.Sub):
                return l - r
            if isinstance(n.op, ast.Mult):
                return l * r
            if isinstance(n.op, ast.Div):
                return l / r
        raise ValueError(f"Disallowed AST node in symbolic_check: {type(n).__name__}")

    return _conv(tree)


def symbolic_check(lhs: str, rhs: str, variables: list[str]) -> dict[str, Any]:
    """Check algebraic equivalence via strict AST-to-SymPy (no sympify/eval), else probe fallback."""
    try:
        import sympy as sp

        syms = {v: sp.Symbol(v) for v in variables}
        l_expr = _ast_to_sympy(lhs, syms, sp)
        r_expr = _ast_to_sympy(rhs, syms, sp)
        diff = sp.simplify(l_expr - r_expr)
        return {
            "equivalent": diff == 0,
            "method": "sympy_exact_ast",
            "residual": str(diff),
        }
    except ImportError:
        rng = random.Random(17)
        for _ in range(25):
            env = {v: rng.uniform(-5.0, 5.0) for v in variables}
            try:
                lv = float(safe_eval_expr(lhs, env))
                rv = float(safe_eval_expr(rhs, env))
            except ZeroDivisionError:
                continue
            if abs(lv - rv) > 1e-8 * max(1.0, abs(lv), abs(rv)):
                return {
                    "equivalent": False,
                    "method": "numeric_probe_fallback",
                    "counterexample": env,
                    "lhs": lv,
                    "rhs": rv,
                }
        return {
            "equivalent": None,
            "method": "numeric_probe_fallback",
            "note": "No discrepancy in 25 probes; install sympy for exact proof",
        }


def register_scientific_primitives(lib: PrimitiveLibrary) -> None:
    specs = [
        PrimitiveSpec("sci.param_sweep", "scientific", "Deterministic grid parameter sweep over safe AST arithmetic expression.",
                      {"expr": CJIRType("str", non_empty=True), "grid": CJIRType("dict"), "max_points": CJIRType("int", min_val=1)},
                      CJIRType("dict"), ("PURE",), ("PURE",), param_sweep, tags=("sweep", "grid", "math")),
        PrimitiveSpec("sci.exact_stats", "scientific", "Welford stats, quantiles, paired bootstrap CI, Wilcoxon, TOST noninferiority.",
                      {"values": CJIRType("list", non_empty=True)},
                      CJIRType("dict"), ("PURE",), ("PURE",), exact_stats, tags=("stats", "bootstrap", "wilcoxon")),
        PrimitiveSpec("sci.exact_rational", "scientific", "Exact rational Gaussian elimination solving Ax=b with zero float drift.",
                      {"matrix_a": CJIRType("list", non_empty=True), "vector_b": CJIRType("list", non_empty=True)},
                      CJIRType("dict"), ("PURE",), ("PURE",), exact_rational_solve, tags=("exact", "linear", "fraction")),
        PrimitiveSpec("sci.matrix_ops", "scientific", "Matrix multiply, trace, transpose, Frobenius norm, exact determinant.",
                      {"op": CJIRType("str"), "a": CJIRType("list", non_empty=True)},
                      CJIRType("dict"), ("PURE",), ("PURE",), matrix_ops, tags=("matrix", "linalg")),
        PrimitiveSpec("sci.counterexample_search", "scientific", "Bounded boundary + deterministic PRNG counterexample search.",
                      {"predicate": CJIRType("str", non_empty=True), "ranges": CJIRType("dict")},
                      CJIRType("dict"), ("PURE",), ("PURE",), counterexample_search, tags=("counterexample", "verify")),
        PrimitiveSpec("sci.dataset_validate", "scientific", "Validate CSV/JSONL schema, nulls, duplicate keys, content hash.",
                      {"path": CJIRType("path", under_workspace=True, non_empty=True)},
                      CJIRType("dict"), ("FS_READ",), ("FS_READ_WORKSPACE",), dataset_validate, tags=("dataset", "csv", "validate")),
        PrimitiveSpec("sci.symbolic_check", "scientific", "Algebraic equivalence check (SymPy exact when installed, probe fallback).",
                      {"lhs": CJIRType("str", non_empty=True), "rhs": CJIRType("str", non_empty=True), "variables": CJIRType("list")},
                      CJIRType("dict"), ("PURE",), ("PURE",), symbolic_check, tags=("symbolic", "sympy", "math")),
    ]
    for s in specs:
        lib.register(s)
