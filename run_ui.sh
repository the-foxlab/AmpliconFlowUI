#!/usr/bin/env bash
set -euo pipefail

# Launch the CVG Workflow Hub Streamlit UI bound strictly to localhost
# so it is only reachable via an authenticated SSH port forward.
#
# First-time setup:
#   ./WorkflowHub/install.sh
#
# Usage:
#   ./WorkflowHub/run_ui.sh [PORT] [--snakefile PATH --input-dir PATH ...]
# Examples:
#   ./WorkflowHub/run_ui.sh 8501
#   ./WorkflowHub/run_ui.sh 8501 --snakefile /path/to/Snakefile --input-dir /path/to/input
#   CVG_SNAKEFILE=/path/to/Snakefile CVG_INPUT_DIR=/path/to/input ./WorkflowHub/run_ui.sh 8501

PORT="8501"
if [[ $# -gt 0 && "$1" =~ ^[0-9]+$ ]]; then
  PORT="$1"
  shift
fi

ENV_NAME="${CVG_UI_CONDA_ENV:-workflow_hub}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_ROOT="${CVG_WORKSPACE_ROOT:-$(cd "${SCRIPT_DIR}/.." && pwd)}"

cd "${WORKSPACE_ROOT}"

# Pre-create default static symlink before Streamlit starts (app.py also updates
# this symlink dynamically if --results-dir or CVG_RESULTS_DIR is overridden).
DEFAULT_RESULTS_DIR="${CVG_RESULTS_DIR:-${WORKSPACE_ROOT}/results/amplicon_flow}"
mkdir -p "${DEFAULT_RESULTS_DIR}"
ln -sfn "${DEFAULT_RESULTS_DIR}" "${SCRIPT_DIR}/static"

# Ensure conda is available in PATH even under non-interactive systemd services
# (needed both to activate the UI env and for Snakemake's --conda-frontend conda).
if ! command -v conda >/dev/null 2>&1 && [[ -d "/opt/miniconda3/condabin" ]]; then
  export PATH="/opt/miniconda3/condabin:${PATH}"
fi

EXTRA_APP_ARGS=()
if [[ $# -gt 0 ]]; then
  EXTRA_APP_ARGS=(-- "$@")
fi

for ENV_BIN in "${HOME}/.conda/envs/${ENV_NAME}/bin" "/opt/miniconda3/envs/${ENV_NAME}/bin"; do
  if [[ -x "${ENV_BIN}/streamlit" ]]; then
    export PATH="${ENV_BIN}:${PATH}"
    exec "${ENV_BIN}/streamlit" run "${SCRIPT_DIR}/app.py" \
      --server.address 127.0.0.1 \
      --server.port "${PORT}" \
      --server.headless true \
      --server.enableStaticServing true \
      --browser.gatherUsageStats false \
      "${EXTRA_APP_ARGS[@]}"
  fi
done

if ! command -v conda >/dev/null 2>&1; then
  echo "Error: Conda environment '${ENV_NAME}' not found and 'conda' is not in PATH." >&2
  echo "Run '${SCRIPT_DIR}/install.sh' to set up the workspace and Conda environment." >&2
  exit 1
fi

exec conda run --no-capture-output -n "${ENV_NAME}" \
  streamlit run "${SCRIPT_DIR}/app.py" \
    --server.address 127.0.0.1 \
    --server.port "${PORT}" \
    --server.headless true \
    --server.enableStaticServing true \
    --browser.gatherUsageStats false \
    "${EXTRA_APP_ARGS[@]}"
