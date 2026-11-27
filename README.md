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

To keep it running permanently in the background under `pipeline_user`, you can run it inside `tmux` or set up a user-level systemd service (`~/.config/systemd/user/cvg-amplicon-ui.service`):

```ini
[Unit]
Description=CVG Amplicon Flow Streamlit UI
After=network.target

[Service]
Type=simple
WorkingDirectory=/home/pipeline_user/shared/researchers/pipeline_user
ExecStart=/home/pipeline_user/shared/researchers/pipeline_user/workflow_ui/run_ui.sh 8501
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
ssh -N -L 8501:127.0.0.1:8501 pipeline_user@<server-hostname>
```

Then open **http://localhost:8501** in any browser. Because Streamlit binds only to `127.0.0.1`, access is restricted to users authorized to SSH into `pipeline_user`.

## 4. Documentation & Styling

- Architecture, Streamlit state flow, detached execution, and static report serving: see [`docs/architecture.md`](docs/architecture.md).
- Custom UI styling lives in [`styles/main.css`](styles/main.css) alongside the theme settings in [`.streamlit/config.toml`](.streamlit/config.toml).
