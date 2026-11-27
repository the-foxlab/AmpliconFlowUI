#!/usr/bin/env bash
set -euo pipefail

# Launch the CVG Amplicon Flow Streamlit UI bound strictly to localhost
# so it is only reachable via an authenticated SSH port forward.
#
# Usage:
#   ./workflow_ui/run_ui.sh [PORT]
# Example:
#   ./workflow_ui/run_ui.sh 8501

PORT="${1:-8501}"
ENV_NAME="${CVG_UI_CONDA_ENV:-cvg_amp_flow_ui}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORKSPACE_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

cd "${WORKSPACE_ROOT}"

# Expose results/amplicon_flow via Streamlit static serving (/app/static/...)
# so report_summary.html and all relative sample links render and open cleanly
# over the same SSH-forwarded port.
mkdir -p "${WORKSPACE_ROOT}/results/amplicon_flow"
ln -sfn "${WORKSPACE_ROOT}/results/amplicon_flow" "${SCRIPT_DIR}/static"

# Ensure conda is available in PATH even under non-interactive systemd services
# (needed both to activate the UI env and for Snakemake's --conda-frontend conda).
if ! command -v conda >/dev/null 2>&1 && [[ -d "/opt/miniconda3/condabin" ]]; then
  export PATH="/opt/miniconda3/condabin:${PATH}"
fi

ENV_BIN="${HOME}/.conda/envs/${ENV_NAME}/bin"
if [[ -x "${ENV_BIN}/streamlit" ]]; then
  export PATH="${ENV_BIN}:${PATH}"
  exec "${ENV_BIN}/streamlit" run "${SCRIPT_DIR}/app.py" \
    --server.address 127.0.0.1 \
    --server.port "${PORT}" \
    --server.headless true \
    --server.enableStaticServing true \
    --browser.gatherUsageStats false
fi

exec conda run --no-capture-output -n "${ENV_NAME}" \
  streamlit run "${SCRIPT_DIR}/app.py" \
    --server.address 127.0.0.1 \
    --server.port "${PORT}" \
    --server.headless true \
    --server.enableStaticServing true \
    --browser.gatherUsageStats false
