#!/usr/bin/env bash
# Independently reproduce the five v0.1.0 verification gates against an exact git revision.
# Runs in a pristine `git archive` export so committed evidence in the working tree is never touched.
# Usage: evaluation/reproduce_gates.sh [REV] [OUT_DIR]
set -uo pipefail
REPO="$(cd "$(dirname "$0")/.." && pwd)"
REV="${1:-ec25882}"
RAW_OUT="${2:-$REPO/evaluation/baseline_${REV}}"
mkdir -p "$RAW_OUT"
OUT="$(cd "$RAW_OUT" && pwd)"
PY="${CJIT_VERIFY_PY:-/usr/bin/python3}"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
git -C "$REPO" archive "$REV" | tar -x -C "$WORK"
cd "$WORK"

run_gate() {
  local name="$1"; shift
  local start end rc
  start=$(date +%s%N)
  ( "$@" ) >"$OUT/$name.log" 2>&1
  rc=$?
  end=$(date +%s%N)
  printf "%s\t%s\t%d\n" "$name" "$rc" "$(( (end - start) / 1000000 ))" >>"$OUT/exit_codes.tsv"
  echo "$name rc=$rc"
}

gate4() {
  set -e
  local H; H="$(mktemp -d)"
  export HOME="$H" CJIT_HOME="$H/.cjit"
  python3 scripts/cjit doctor --format compact
  "$PY" install/install.py --target all --scope user --mode symlink
  local SPEC='{"program_id":"smoke_stats","name":"smoke_stats","version":"1.0.0","inputs":{"values":{"base":"list"}},"outputs":{"stats":"n0"},"nodes":[{"id":"n0","kind":"PRIMITIVE","op_ref":"sci.exact_stats","args":{"values":"$input:values"},"out_type":{"base":"dict"},"effects":["PURE"],"capabilities_required":["PURE"]}],"allowed_effects":["PURE"],"allowed_capabilities":["PURE"]}'
  "$H/.local/bin/cjit" --adapter claude-code --format compact compile "$SPEC" --scope shared --activate
  "$H/.local/bin/cjit" --format compact verify smoke_stats
  "$H/.local/bin/cjit" --adapter codex --format compact run smoke_stats --inputs '{"values":[10,20,30]}'
  "$H/.local/bin/cjit" --format compact invalidate --harness-id smoke_stats --reason smoke --scope shared
  "$PY" install/install.py --uninstall --scope user
  python3 examples/end_to_end_demo.py
  rm -rf "$H"
}

: >"$OUT/exit_codes.tsv"
{
  echo "revision=$(git -C "$REPO" rev-parse "$REV")"
  echo "date_utc=$(date -u +%FT%TZ)"
  echo "kernel=$(uname -srm)"
  echo "verify_python=$("$PY" --version 2>&1) ($PY)"
  echo "path_python=$(python3 --version 2>&1) ($(command -v python3))"
  echo "bwrap=$(bwrap --version 2>&1 || echo missing)"
  "$PY" - <<'EOF'
import importlib
for m in ("z3", "hypothesis", "sympy", "pytest", "yaml", "numpy"):
    try:
        mod = importlib.import_module(m)
        v = getattr(mod, "__version__", None) or (mod.get_version_string() if m == "z3" else "?")
        print(f"{m}={v}")
    except Exception as e:  # pragma: no cover
        print(f"{m}=MISSING ({type(e).__name__})")
EOF
  echo "nproc=$(nproc)"
} >"$OUT/environment.txt"

run_gate G1_verify_math "$PY" benchmarks/verify_math.py
run_gate G2_pytest env PYTHONPATH=src "$PY" -m pytest -q -p no:cacheprovider
run_gate G3_validate_skill "$PY" install/install.py --validate-skill
run_gate G4_cross_host_smoke gate4
run_gate G5_benchmarks "$PY" benchmarks/run_all.py --verify-reproducibility
cp benchmarks/results/latest.json "$OUT/G5_latest.json" 2>/dev/null || true
echo "wrote $OUT"
