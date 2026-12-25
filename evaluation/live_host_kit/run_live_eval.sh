#!/usr/bin/env bash
# Turnkey portable live-host evaluation runner for Codex CLI, Gemini CLI, and Claude Code.
# Uses only the user's pre-authenticated local host CLI; refuses to mock or bypass unavailable hosts.
set -euo pipefail

KIT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${KIT_DIR}/../.." && pwd)"
PYTHON_BIN="${CJIT_PYTHON:-/usr/bin/python3}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
fi

HOST="${1:-codex}"
CONFIG="${2:-E_phase4_cjit}"
OUT_DIR="${3:-${REPO_ROOT}/evaluation/live_runs/$(date +%Y%m%d_%H%M%S)_${HOST}_${CONFIG}}"

if [[ "${HOST}" == "--help" || "${HOST}" == "-h" ]]; then
  echo "Usage: $0 <codex|gemini|claude> <config_id> [output_dir]"
  exit 0
fi

case "${HOST}" in
  codex)  HOST_BIN="codex" ;;
  gemini) HOST_BIN="gemini" ;;
  claude) HOST_BIN="claude" ;;
  *) echo "Error: unknown host '${HOST}'. Use codex, gemini, or claude." >&2; exit 2 ;;
esac

if ! command -v "${HOST_BIN}" >/dev/null 2>&1; then
  echo "PENDING_LIVE_HOST_RUN: host CLI '${HOST_BIN}' is not installed or not on PATH in this environment." >&2
  echo "Install/authenticate '${HOST_BIN}' on your workstation and re-run: $0 ${HOST} ${CONFIG}" >&2
  exit 3
fi

mkdir -p "${OUT_DIR}/runs"
WORK_ROOT="$(mktemp -d -t cjit_live_eval_XXXXXX)"
cleanup() {
  "${PYTHON_BIN}" "${REPO_ROOT}/install/install.py" --uninstall --scope project --project "${WORK_ROOT}" >/dev/null 2>&1 || true
  rm -rf "${WORK_ROOT}"
}
trap cleanup EXIT

echo "[1/4] Staging frozen fixtures under isolated project ${WORK_ROOT}..."
mkdir -p "${WORK_ROOT}/pkg_repo" "${WORK_ROOT}/tests"
printf 'def add_ok(a, b):\n    return a + b\n' > "${WORK_ROOT}/pkg_repo/core.py"
printf 'def unsafe_helper(s):\n    return eval(s)\n' >> "${WORK_ROOT}/pkg_repo/core.py"
printf '{"schema_version": 1, "strict": true}\n' > "${WORK_ROOT}/schema.json"
printf 'line 1\nline 2\nPlease recieve confirmation.\n' > "${WORK_ROOT}/README_NOTE.md"
cat > "${WORK_ROOT}/research_refs.csv" << 'CSV'
id,bibliographic_citation,primary_url,publication_status,verified_results
r1,Author One (2025),https://arxiv.org/abs/2501.00001,published,verified
r2,Author Two (2026),https://arxiv.org/abs/2601.00002,preprint,verified
r2,Author Dup (2026),https://arxiv.org/abs/2601.00002,preprint,duplicate
CSV

if [[ "${CONFIG}" == "E_phase4_cjit" || "${CONFIG}" == "D_phase2_cjit" ]]; then
  echo "[2/4] Installing Caveman JIT skill (project-scoped isolation)..."
  "${PYTHON_BIN}" "${REPO_ROOT}/install/install.py" \
    --target "${HOST}" --scope project --project "${WORK_ROOT}" --mode copy >/dev/null
else
  echo "[2/4] Baseline config ${CONFIG}: skipping Caveman JIT skill install."
fi

echo "[3/4] Dispatching frozen fixtures via ${HOST_BIN} (config=${CONFIG})..."
"${PYTHON_BIN}" - << 'PY' "${KIT_DIR}/fixtures/tasks.json" "${WORK_ROOT}" "${OUT_DIR}/runs" "${HOST}" "${CONFIG}" "${REPO_ROOT}"
import json, subprocess, sys, time
from pathlib import Path

fixtures = json.loads(Path(sys.argv[1]).read_text())
work_root = Path(sys.argv[2])
runs_dir = Path(sys.argv[3])
host = sys.argv[4]
config = sys.argv[5]
repo_root = Path(sys.argv[6])

sys.path.insert(0, str(kit := (repo_root / "evaluation" / "live_host_kit")))
from score_results import verify_task_outcome  # type: ignore

prefix_hint = {
    "A_vanilla": "",
    "B_concise_only": "Be maximally concise and terse in all explanations while remaining strictly accurate.\n",
    "C_native_tools": "Prefer fast native shell tools (rg, python3, jq) directly over heavy multi-step text parsing.\n",
    "D_phase2_cjit": "Use installed caveman-jit CLI steps (route, compile, verify, run) carefully.\n",
    "E_phase4_cjit": "Use installed caveman-jit skill (scripts/cjit exec); bypass cleanly on trivial 1-line edits.\n",
}[config]

for t in fixtures["tasks"]:
    tid = t["task_id"]
    t_dir = runs_dir / tid
    t_dir.mkdir(parents=True, exist_ok=True)
    raw_log = t_dir / "session.log"
    prompt = prefix_hint + t["prompt"]
    if host == "codex":
        cmd = ["codex", "exec", "--json", "--cd", str(work_root), prompt]
    elif host == "gemini":
        cmd = ["gemini", "-p", prompt, "--output-format", "json"]
    else:
        cmd = ["claude", "-p", prompt, "--output-format", "stream-json"]

    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=work_root, capture_output=True, text=True, timeout=300)
    wall_s = time.perf_counter() - t0
    raw_log.write_text((proc.stdout or "") + "\n" + (proc.stderr or ""), encoding="utf-8")

    # Deterministic check on T6/others where inspectable directly
    v = verify_task_outcome(t, work_root)
    (t_dir / "run_record.json").write_text(json.dumps({
        "task_id": tid,
        "host": host,
        "config": config,
        "exit_code": proc.returncode,
        "wall_s": round(wall_s, 3),
        "raw_log_file": "session.log",
        "passed": v.get("passed", proc.returncode == 0),
        "verifier": v,
    }, indent=2))
PY

echo "[4/4] Scoring & redacting results..."
"${PYTHON_BIN}" "${KIT_DIR}/score_results.py" --runs-dir "${OUT_DIR}/runs" --out "${OUT_DIR}/summary_raw.json"
"${PYTHON_BIN}" "${KIT_DIR}/export_redacted.py" \
  --input "${OUT_DIR}/summary_raw.json" \
  --output "${OUT_DIR}/summary_redacted.json" \
  --workspace-root "${WORK_ROOT}"
echo "Completed. Redacted report written to ${OUT_DIR}/summary_redacted.json"
