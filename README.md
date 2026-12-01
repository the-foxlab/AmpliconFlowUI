# CVG Amplicon Flow — Streamlit Web UI

Lightweight internal web interface for generating/editing `sample_sheet.csv`, running Snakemake dry-runs and full runs, monitoring progress, and downloading results.

## 1. One-Time Setup (Conda Environment)

Create the combined Snakemake + Streamlit environment (mirrors `pipelines/CVG_Amplicon_Flow/requirements/requirements_base_env.yaml` plus `streamlit` and `pyyaml`):

```bash
conda env create -f workflow_ui/environment_ui.yaml
```

## 2. Start the Web UI on the Linux Server

Run bound strictly to `127.0.0.1` (default port `8501`, or pass any free port):

```bash
./workflow_ui/run_ui.sh 8501
```

### Optional: Custom Project Structure at Startup
All paths default to the standard workspace layout (`pipelines/CVG_Amplicon_Flow/Snakefile`, `input/`, `results/amplicon_flow/`). You can override them at startup via CLI flags, `CVG_*` environment variables, or `--project-config <yaml>`:

```bash
./workflow_ui/run_ui.sh 8501 \
  --snakefile /path/to/Snakefile \
  --input-dir /path/to/input \
  --results-dir /path/to/results
```

Supported flags (and matching env vars): `--workspace-root` (`CVG_WORKSPACE_ROOT`), `--snakefile` (`CVG_SNAKEFILE`), `--workflow-config` (`CVG_WORKFLOW_CONFIG`), `--input-dir` (`CVG_INPUT_DIR`), `--fastq-dir` (`CVG_FASTQ_DIR`), `--ref-dir` (`CVG_REF_DIR`), `--bed-dir` (`CVG_BED_DIR`), `--respro-dir` (`CVG_RESPRO_DIR`), `--sample-sheets-dir` (`CVG_SAMPLE_SHEETS_DIR`), `--config-file` (`CVG_CONFIG_FILE`), `--results-dir` (`CVG_RESULTS_DIR`), `--max-cores` (`CVG_MAX_CORES`), `--project-config` (`CVG_PROJECT_CONFIG`).

To keep it running permanently in the background, you can run it inside `tmux` or set up a user-level systemd service (`~/.config/systemd/user/cvg-amplicon-ui.service`):

```ini
[Unit]
Description=CVG Amplicon Flow Streamlit UI
After=network.target

[Service]
Type=simple
WorkingDirectory=/path/to/workspace
ExecStart=/path/to/workspace/workflow_ui/run_ui.sh 8501
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
```

Then enable and start it:

```bash
systemctl --user daemon-reload
systemctl --user enable --now cvg-amplicon-ui.service
```

## 3. Connect from a Workstation (SSH Port Forwarding)

From a user's Windows/Mac/Linux laptop:

```bash
ssh -N -L 8501:127.0.0.1:8501 <user>@<server-hostname>
```

Then open **http://localhost:8501** in any browser.

> **Security note:** This app has no built-in authentication and can edit `config.yaml` and launch Snakemake workflows as the service user. It is designed strictly for `127.0.0.1` + SSH port forwarding on trusted hosts—do **not** bind to `0.0.0.0` or expose it directly on a public or untrusted multi-user network.

## 4. Documentation & Styling

- Architecture, Streamlit state flow, detached execution, and static report serving: see [`docs/architecture.md`](docs/architecture.md).
- Custom UI styling lives in [`styles/main.css`](styles/main.css) alongside the theme settings in [`.streamlit/config.toml`](.streamlit/config.toml).
