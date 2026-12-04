# Architecture & Streamlit Logic

This document explains how the `WorkflowHub` application is structured, how Streamlit state and reruns are managed, how Snakemake jobs run safely in the background, and how interactive HTML reports are served over a single SSH-forwarded port.

---

## 1. Directory Layout & Separation of Concerns

```text
WorkflowHub/
├── app.py                              # Thin Streamlit entrypoint & multi-app router
├── install.sh                          # Idempotent workspace installer (dirs, git clone, conda env)
├── run_ui.sh                           # Localhost-only launcher (creates static symlink & starts Streamlit)
├── environment_ui.yaml                 # Lightweight UI Conda env (workflow_hub: Streamlit, Pandas, PyYAML)
├── common/                             # Shared across all apps in CVG Workflow Hub
│   ├── assets.py                       # CSS stylesheet & SVG icon file loaders
│   ├── formatters.py                   # Elapsed time, mtime, and file-size formatters
│   ├── home.py                         # CVG Workflow Hub start home page (minimal app tiles)
│   ├── io.py                           # Pure-Python atomic file/JSON writers, slug & UTC helpers
│   └── ui.py                           # Shared left nav rail, page/step headers, data_editor helpers
├── tests/                              # Pure-logic unit tests mirroring package structure
│   ├── common/
│   ├── amplicon_flow/
│   └── sample_sheet_generator/
├── apps/                               # Self-contained per-app packages
│   ├── amplicon_flow/                  # AmpliconFlow application
│   │   ├── __init__.py                 # configure_app() & render_app() entrypoint
│   │   ├── run_wrapper.py              # Detached subprocess supervisor for Snakemake runs
│   │   ├── core/                       # Pure-Python backend (zero Streamlit imports)
│   │   │   ├── paths.py                # Workspace paths, run-ID naming helpers, atomic JSON writer
│   │   │   ├── config_io.py            # Dynamic workflow config.yaml schema & atomic I/O
│   │   │   ├── discovery.py            # FASTQ runs, FASTA/BED panels, ResPro DB discovery
│   │   │   ├── sample_sheet.py         # Standalone FASTA/BED parsers, FASTQ prefill, CSV validation
│   │   │   ├── runner.py               # Snakemake CLI builder, locked launch, cancel, log parsing
│   │   │   └── results.py              # Reports discovery, static URLs, curated ZIP, cleanup
│   │   └── views/                      # Streamlit UI views for AmpliconFlow
│   │       ├── ui_helpers.py           # Page header + top-right run status bar, DataFrame sync, Save-As
│   │       ├── sidebar.py              # Static non-collapsible left nav rail + All Apps button
│   │       ├── new_run.py              # Step 1–3: input selection, sample table, validate & launch
│   │       ├── monitor.py              # Live progress, rule-level error diagnostics, cancel/force-stop
│   │       ├── reports.py              # Interactive reports, Save-As ZIP export, Storage & Cleanup
│   │       └── settings.py             # Full config.yaml editor (all sections collapsed by default)
│   └── sample_sheet_generator/         # Illumina MiSeq i100 Series Sample Sheet v2 Generator
│       ├── __init__.py                 # render_app() entrypoint
│       ├── data/plates/                # Built-in YAML index plates (NEB E6440) + custom/ imports
│       ├── core/                       # Pure-Python backend (plates, generator, validation)
│       └── views/                      # 4-step Streamlit wizard (plate grid, samples, options, review)
├── .streamlit/
│   └── config.toml                     # Theme palette & static serving toggle
├── styles/
│   ├── main.css                        # All custom CSS (kept separate from Python)
│   ├── icons/                          # SVG icon files loaded via load_svg_icon()
│   └── save_as_button.html             # Save-As file picker button using File System Access API
├── docs/
│   └── architecture.md                 # This document
├── static -> ../results/amplicon_flow  # Symlink (ignored by Git; zero extra disk usage)
└── .runs/                              # Per-run matching app logs & status.json (ignored by Git)
```

Keeping each app self-contained under `apps/<app_name>/` (with its own pure-Python `core/` free of Streamlit imports) makes it easy to add new tools alongside AmpliconFlow while sharing styling, icons, formatters, and the Hub launcher via `common/` and `styles/`.

---

## 2. Streamlit Execution Model & Session State

Streamlit re-executes `app.py` from top to bottom on every user interaction. Persistent working state is held in `st.session_state`:

### Multi-App Hub & Static Left Navigation (`active_app`, `nav_page`, `_redirect_page`)
- `app.py` opens on **CVG Workflow Hub** (`common/home.py`) when `st.session_state["active_app"]` is unset, hiding the sidebar so the minimal app tiles sit cleanly full-width. Each tile displays only its icon, app name, and an `(i)` info popover; clicking anywhere on the **AmpliconFlow** tile opens the app.
- Inside **AmpliconFlow** (`active_app == "amplicon_flow"`), `apps/amplicon_flow/views/sidebar.py` renders a static, non-collapsible left navigation rail with an **All Apps** button at the top and four navigation tiles (`New Run`, `Monitor`, `Reports`, `Settings`) using stable keys and `on_click` callbacks for flicker-free single-pass switching.
- Live run status is shown in a compact status bar in the top-right header (`render_page_header()` in `apps/amplicon_flow/views/ui_helpers.py`) using a lightweight `@st.fragment(run_every=2)` only while a run is active.
- When an action inside a page needs to navigate programmatically (for example, jumping to **Monitor** immediately after clicking **Save & Start Run**), it sets `st.session_state["_redirect_page"] = "Monitor"` and calls `st.rerun()`. At the top of `render_sidebar()`, `_redirect_page` is popped into `nav_page`.

### Sample Sheet Editor (`sample_df`, `latest_edited_df`, `editor_version`, `fastq_lookup`)
1. Clicking **Load Samples** (or **Load Sheet**) calls `backend.prefill_sample_rows()` / `backend.load_existing_sheet_as_rows()` and stores the resulting DataFrame in `st.session_state["sample_df"]`.
2. `st.data_editor` displays only compact columns (`Use`, `Sample`, `Target Panel`, `ResPro DB`, optional `BED File`, `R1`, `R2`). Full absolute FASTQ paths are preserved both in hidden columns and in `st.session_state["fastq_lookup"]`.
3. Because `st.data_editor` caches user edits under its widget `key`, programmatic updates from the **Bulk assign…** popover update `sample_df` and increment `editor_version` (`sample_editor_0` → `sample_editor_1`), cleanly resetting the editor widget to reflect the bulk edit.

---

## 3. Discovery, Validation & Config Management

- **Fast SMB discovery:** `discover_run_folders()` lists only immediate subdirectories under `input/fastq/smb_raw_data/` sorted newest-first by `mtime`, avoiding slow recursive scans over network mounts. Paired `*.fastq.gz` files are scanned directly inside the selected run's `Fastq/` folder (without reading Illumina CSV sample sheets).
- **Paired or Separate FASTA + BED selection:** `discover_reference_panels()` pairs matching stems between `input/reference/*.fasta` and `input/bed/*.bed` by default, while **Separate FASTA & BED** mode (and the **Custom BED** table toggle) allows selecting FASTA and BED independently. `validate_fasta_bed_pair()` checks live that every chromosome/contig in the BED exists in the selected (multi)-FASTA.
- **Synchronized Run IDs:** Each run gets a unique directory name `<base_name>__YYYYMMDD_HHMMSS` used identically in both `results/amplicon_flow/<run_id>` and `WorkflowHub/.runs/<run_id>` (so rerunning the same base name with different settings never overwrites previous reports or logs). `display_run_name()` strips the suffix so the internal ID is never shown in the UI. Deleting a run in **Storage & Cleanup** removes both folders together.
- **Pre-launch validation:** Before writing anything, `resolve_rows_to_sheet_records()` checks:
  - At least one sample is selected and every sample name matches `^[A-Za-z0-9._-]+$` with no duplicates.
  - Every `r1`, `r2`, `reference_fasta`, optional `bed`, and optional `respro_db` exists on disk.
  - Every BED reference name exists in its paired FASTA header (using the standalone `read_fasta_names` and `read_bed_names` functions in `core/sample_sheet.py`).
- **Atomic, workflow-driven `config.yaml` management:** `parse_workflow_config_schema()` parses sections, defaults, types (including lists), and inline comments directly from the workflow's base `config.yaml` (e.g. `pipelines/CVG_Amplicon_Flow/config.yaml`) instead of hardcoding parameter definitions. `diff_configs()` highlights any modified, newly added, or active-only keys in **Settings** with one-click sync/reset. `update_config_yaml_in_place()` updates top-level keys line-by-line and writes atomically via temp-file replace.
- **Configurable project structure:** `core/paths.py` resolves all paths from CLI flags (`--snakefile`, `--input-dir`, `--results-dir`, etc.), `CVG_*` environment variables, or `--project-config <yaml>`, falling back to the default workspace layout.

---

## 4. Detached Snakemake Execution & Live Monitoring

### Why `run_wrapper.py` Exists
Long-running Snakemake pipelines must not be tied to a Streamlit request thread; otherwise closing a browser tab, losing SSH, or restarting Streamlit would lose tracking or kill the workflow.

- **Separated UI & Snakemake Conda environments:** The web app runs in a lightweight `workflow_hub` Conda environment (`environment_ui.yaml`), while Snakemake executes in its own dedicated pipeline environment (`cvg_amp_flow_base`, configurable via `--snakemake-env` / `CVG_SNAKEMAKE_ENV`). Both `run_snakemake_sync()` and `run_wrapper.py` activate the Snakemake env via `source conda.sh && conda activate <env> && exec "$@"`, replacing the shell with Snakemake so PID tracking and signal handling stay direct and unbuffered.
- **Dry-runs (`snakemake -n`):** Executed synchronously via `subprocess.run()` in `run_snakemake_sync()` inside the Snakemake Conda environment so the user gets immediate pass/fail feedback and planned job counts.
- **Full runs:** Launched via `subprocess.Popen(..., start_new_session=True)` invoking `run_wrapper.py --conda-env <env>`, serialized by an exclusive `fcntl.flock` lockfile (`.runs/.launch.lock`) with `wrapper_pid` written atomically to `status.json` before returning (eliminating startup and concurrent-launch races). Supports optional `--notemp`.
- **Lifecycle tracking:** `start_full_run()` saves provenance snapshots of `config.yaml` and `sample_sheet.csv` into `WorkflowHub/.runs/<run_id>/`, then `run_wrapper.py`:
  1. Writes `WorkflowHub/.runs/<run_id>/status.json` (`wrapper_pid`, `child_pid`, `status`, timestamps, command, paths) atomically via `common/io.py`.
  2. Streams combined stdout/stderr directly to `snakemake.log`.
  3. Catches `SIGTERM`/`SIGINT`, sets `status: "cancelling"`, and forwards `SIGTERM` to Snakemake so `.snakemake/locks` are released cleanly on cancel.
  4. Persists the final status (`completed`, `failed`, `cancelled`) and `exit_code` when Snakemake exits, even if nobody has the browser open.

### Conditional Auto-Refresh & Rule Error Extraction
- On the **Monitor** view, `_render_monitor_body_live()` is decorated with `@st.fragment(run_every=1)` and is invoked **only** when `get_active_run()` detects an active run; once the run finishes, it triggers one full rerun so the sidebar returns to `IDLE` and polling stops.
- Progress is parsed in O(1) memory from bounded head/tail chunks of `snakemake.log` (`X of Y steps (Z%) done`).
- If a run fails, `extract_snakemake_rule_errors()` parses `Error in rule <name>:` blocks from `snakemake.log`, reads each failing rule's own `stderr` log from disk, and displays the exact error message (plus contextual hints, e.g., when `profile_with_respro` receives an empty VCF/alignment).

---

## 5. Clickable Reports Over a Single SSH Port

Users access the app via a single SSH port forward (`ssh -N -L 8501:127.0.0.1:8501 ...`). To render `report_summary.html` with working relative links (`<sample>/<sample>.respro.html`, `<sample>/<sample>_plot.html`) without opening a second port or pushing 25+ MB HTML payloads over Streamlit's WebSocket:

1. `run_ui.sh` and `.streamlit/config.toml` enable Streamlit's built-in static file server (`enableStaticServing = true`).
2. `WorkflowHub/static` is maintained as a symlink pointing directly to `results/amplicon_flow` (taking zero extra disk space).
3. Streamlit serves any file under `results/amplicon_flow/` natively at `/app/static/<relative_path>` with `Content-Type: text/html`.
4. The **Reports** view (and **Monitor** upon completion) embeds the report via `components.iframe("/app/static/<run>/report_summary.html")` and provides an **Open Fullscreen ↗** link button. Because the browser loads the report from a real same-origin URL, every relative link inside it resolves natively.
