# Casebook

<img src="assets/app-icon_256.png" width="96" align="right" alt="Casebook Icon">

**A local engineering data workbench that turns Aspen Plus simulation results into searchable, comparable, and exportable deliverables.**

With an active Aspen Plus simulation open, click **"Read Current Case"** to inspect streams, equipment blocks, tray-by-tray column profiles, and interactive flowsheets in a local desktop window—complete with **multi-case comparison**, **pipe / pump / heat-exchanger sizing**, **dual-volume Word balance reports**, and **Excel / AI-ready exports**.

[简体中文](README.md) | **English**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![Version: v1.11.1](https://img.shields.io/badge/version-v1.11.1-0F766E)](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.11.1)
[![Install Guide](https://img.shields.io/badge/Install%20Guide-docs%2Finstall.md-4D6BFE)](docs/install.md)

> **Disclaimer & Privacy Notice**
> - **Sample Data**: The bundled sample database comes from sanitized personal coursework/competition models for demo purposes only—**never use it for actual engineering design**.
> - **Software & Standards**: Unaffiliated with AspenTech. Bundles no Aspen Plus; the built-in parameter tables contain only extracted numeric values—no standard text or copyrighted figures—and never replace the official standards (see [`DISCLAIMER.md`](DISCLAIMER.md)).
> - **Local Privacy**: All cases, standard tables, and configs stay strictly under local `data/` and are **never uploaded**. The only outbound network action is a manual **"Check for Updates"** `HEAD` request to `github.com`.

---

## Design Principles

- **Non-Intrusive Read-Only Attachment**: Connects to an open Aspen Plus document via Windows COM (`FindNode` / `.Value` only)—no extra license seat, no edits, re-runs, or saves.
- **Local Snapshots & Content-Hash Identity**: Appends immutable snapshots to local SQLite (`data/cases.db`) and identifies models by file `sha256` hash so manual inputs carry over without cross-model contamination.
- **Strict Null-Safety**: Converts units per field from Aspen's native `UnitString`. Unrecognized units or missing properties stay blank and flagged—never replaced with `0` or guesses.
- **Fact-Based Diagnostics**: Performs three-state convergence judgment, error impact tracing, conservation self-checks, and code validations (`V1–V22`) with transparent engineering boundaries.

---

## Quick Start

### 1. Download & Launch

| Method | Steps |
| :--- | :--- |
| **Windows Bundle (Recommended)** | Download `Casebook-windows-x64.zip` (~40 MB) from [Releases](https://github.com/DonkeyHeng/Casebook/releases), extract, and run `Casebook-Desktop.exe` (native WebView2 window, no browser required). |
| **From Source (Python 3.10+)** | Clone the repo and double-click **`start.cmd`** (checks dependencies, launches the window, and stops the server on close). |
| **Troubleshooting** | See **[docs/install.md](docs/install.md)** (plain text: [`docs/install-text.txt`](docs/install-text.txt)). |

```bash
git clone https://github.com/DonkeyHeng/Casebook.git
cd Casebook
python -m pip install -r requirements.txt
python -m app.api   # Opens the app window automatically (default: http://127.0.0.1:8000)
```

### 2. Three-Step Workflow

1. **Run Simulation**: Open your `.apw` model in Aspen Plus and finish a run.
2. **Read Case**: Click **"Read Current Case"** in the sidebar (~15–40 s for 100 streams).
3. **Inspect & Export**: Browse streams, equipment, flowsheets, sizing tabs, or balance reports; export Excel, Word, or AI packs from the toolbar.
   > *Tip: the parameter tables needed by Pipe and Heat-Exchanger sizing are **bundled** under `datasets/`—no import required. To add exotic materials or company standards, import same-schema CSVs via **"Standard Tables"** (they override matching keys only).*

### 3. Offline Demo (No Aspen Plus Required)

Includes a sanitized real-world abnormal snapshot (121 streams, 77 blocks, 214 connections, 401 column stages, 7 pumps, featuring a dry tray in `T0202` and non-convergence in `T0205`; see [`samples/README.md`](samples/README.md)):

- **Desktop Bundle**: Click **"Load Sample Case"** on the empty home screen (or run `Casebook-Desktop.exe --sample`). Existing DB is backed up to `cases.db.bak`.
- **From Source**: Copy `samples/case-23-error.db` to `data/cases.db` and launch.

---

## Core Capabilities

### 1. Acquisition, Diagnostics & Storage
- **Full-Flow Extraction & Unit Normalization**: Extracts streams, blocks, connections, and column profiles in the background, normalizing to `℃ / bar / kg·h⁻¹ / kmol·h⁻¹ / m³·h⁻¹ / kW / m²` while keeping raw Aspen values. Supports on-demand (or bulk) stream composition reads and CAS component mapping.
- **Three-State Verdict, Impact & Conservation Checks**: Consolidates run codes, `BLKSTAT`, and tear streams into `OK / Warning / Error`, traces affected streams across the topology, and runs equipment-wide **enthalpy balance** and non-reactive **molar-flow self-checks**.
- **Offline Recomputation & Multi-Case Comparison**: Compares any two cases side by side (`Base / Compare / Delta`) and recomputes legacy cases offline via `tools.repair_cases --apply` after rule updates.

### 2. Visualization
- **Nine Equipment-Family Tabs**: Groups blocks into Columns, Heat Exchangers, Separators, Reactors, Pumps, Turbines, Fluid Movers, Mixers/Splitters, and Others, sorted by severity.
- **Column Profiles & Interactive Flowsheet**: Synchronized tray-by-tray curves and tables; auto-layered flowsheet with zoom/pan, two-hop focus, **SVG / PNG** export, and System / Light / Dark themes.

### 3. Engineering Sizing (Piping · Pumps · Heat Exchangers)
- **Pipe Sizing (`V1–V22`)**: automatic sizing (`DN15–DN1000`, GB/T 20801.1-2025 wall thickness + process minimum floor, HG/T 20519.6 piping classes), including vacuum external buckling pre-screening, liquid static head, two-phase velocity limits, and **GB 50235-2010 §8.6 pressure testing & thin-wall yield checks**.
- **Pump Sizing & Line Sync**: Computes available $\text{NPSH}_a$ and suggested motor ratings; floating window pairs detailed parameters, suction/discharge line friction (Colebrook / Gu Yuzhen / manual $\lambda$, synced with Piping DN), selection ledger, and a unified **AI Pump Selection Prompt**.
- **Heat-Exchanger Sizing (L1 / L2)**: Dual-channel extraction for HeatX (process-process) and Heater (process-utility); L1 duty/LMTD/area checks; L2 geometric pre-selection via GB/T 28712.2, tube/shell hydraulics, 9 standardized property-gap codes, and **4-sheet EDR input export**.

### 4. Balance Reports & Exports
- **Dual-Volume Word Balance Reports**: Infers process battery limits for confirmation, runs two-tier mass balance (`0.5%` tolerance), and exports standalone **Material Balance** and **Energy Balance** `.docx` reports.
- **Multi-Format Exports**: 7–8 sheet Excel workbook, family-specific Excel, 10-column Pipe Schedule Word, 15-column Heat-Exchanger Schedule, three bundled `.docx` Calculation Manuals, and LLM-ready **AI Analysis Packs (`.zip`)**.

### 5. Local Security & QA
- Localhost-only server with `Host` allowlisting, `Origin` checks, and payload size caps; all user data isolated in `data/` (preserve `data/` when upgrading).
- **1,800+** offline automated checks (`pytest`, `selftest`, headless `check_render.mjs`, and `check_public_safe` secret scanner).

---

## Requirements & Engineering Boundaries

### Environment
- **OS & Software**: Windows 10 / 11 + licensed **Aspen Plus** (verified on V15; compatible with V11 / V12.1+ layouts).
- **Session**: Must run in an **interactive local desktop session** at the **same privilege level** as Aspen Plus.

### Known Boundaries
- **Prerequisites**: the standard parameter tables for Pipe sizing and Heat-Exchanger L2 are built in (compact numeric tables from GB/T 17395-2024, GB/T 20801.1-2025 and GB/T 28712.2-2023), so no user-supplied CSVs are required; pump $\text{NPSH}_a$ requires `PBUB` (or manual $p_v$); component mass flows in balance reports require reading all stream compositions.
- **Piping**: Max **DN1000**; vacuum buckling is an **elastic pre-screen only** (not a formal drawing check; use GB/T 150.3 charts above 300 °C); line friction covers pump suction/discharge circuits only (**no plant-wide hydraulic balance**); GB 50235 pressure testing covers above-ground metallic piping only (**buried, cast-iron, and jacketed piping are not covered**).
- **Pumps & Units**: Computes $\text{NPSH}_a$ only ($\text{NPSH}_r$ comes from vendor curves); verified under `MET` / `METCBAR` unit sets (`ENG` derived by definition, not yet live-tested).

---

## Frequently Asked Questions (FAQ)

<details>
<summary><strong>1. "Read Current Case" fails to connect to Aspen Plus</strong></summary>

Check: ① Aspen Plus has a model (`.apw`/`.bkp`) open; ② both run in an interactive local Windows session; ③ both share the same privilege level (standard vs. Administrator). Run `python tools/probe_aspen.py` to diagnose COM visibility.
</details>

<details>
<summary><strong>2. Why do stream compositions load only when clicked?</strong></summary>

Each stream requires 54 COM calls, so compositions load on demand (~264 ms first click, cached thereafter). Check **"Read all stream compositions"** before capturing if you need component mass flows in balance reports, or run `python tools/fill_composition.py` while Aspen is open.
</details>

<details>
<summary><strong>3. What do the built-in tables cover, and how do I extend them?</strong></summary>

`datasets/` bundles compact numeric tables for GB/T 17395-2024 Tables 1 & 4, GB/T 20801.1-2025 Table B.1, and the GB/T 28712.2-2023 exchanger series; they load at startup, so **a fresh clone works with zero configuration**. See [`datasets/data-manifest.md`](datasets/data-manifest.md) for the file list.

To add grades, exotic materials, or company standards, import same-schema CSVs via **"Standard Tables"** (templates and extraction prompts are built into the dialog). Imported files stay local under `data/preview/…` and override matching primary keys without wiping the built-ins. Page indexes and prompts: [`docs/pipe-standards-index.md`](docs/pipe-standards-index.md), [`docs/pipe-standards-extract-prompt.md`](docs/pipe-standards-extract-prompt.md).
</details>

<details>
<summary><strong>4. Why are pump parameters or NPSHₐ shown as `—`?</strong></summary>

- **Blank table**: Legacy snapshot—re-read or run `python -m tools.repair_cases --apply`.
- **Blank $\text{NPSH}_a$**: Missing bubble-point $p_v$. Enter manually (inheritable across cases) or add a `pv` property set (`PBUB`) in Aspen (see [`docs/pump-selection-plan.md`](docs/pump-selection-plan.md) §3.6). Two-phase inlets are skipped automatically.
</details>

<details>
<summary><strong>5. Why is the selected pipe wall thicker than the hoop-stress value?</strong></summary>

Beyond pressure thickness, corrosion allowance, and mill tolerance, Casebook applies a stiffness-based **process minimum wall floor** (`2.0 mm` for `DN10–25` up to `10 mm` for `DN700–1000`). Enable **"Show Calculation Details"** to inspect intermediate columns.
</details>

<details>
<summary><strong>6. Material selection, default velocities, and non-converged runs?</strong></summary>

- **Materials**: Not auto-selected; follows rules in `data/config/piping-classes.json` (defaults to `S30408`; available grades follow your imported Table B.1).
- **Velocities**: Editable live in the Piping toolbar (defaults: liquid `1.5`, gas `15`, two-phase `8`, pump suction `0.8 m/s`).
- **Non-converged runs**: Saved with warning banners, isolated from default stats/comparisons, with full error messages preserved.
</details>

---

## Documentation

**For users**: [`docs/install.md`](docs/install.md) (setup & troubleshooting) · [`docs/balance-report.md`](docs/balance-report.md) (balance reports) · three calculation manuals (`docs/casebook-*-calc-manual.docx`, exportable from the UI) · [`docs/README.md`](docs/README.md) (first table of the index)

**For developers**: [`docs/README.md`](docs/README.md) (second table: architecture, sizing plans, API, archives) · [`app/README.md`](app/README.md) · [`docs/conventions.md`](docs/conventions.md) · [`docs/api.md`](docs/api.md)

<details>
<summary><strong>Expand for Repository Structure & CLI Reference</strong></summary>

```text
Casebook/
├── start.cmd            # Windows launcher
├── requirements.txt     # Python dependencies
├── app/                 # Core source: aspen (COM), store (SQLite), design, export, api, web, cli
├── tests/               # pytest regression suite
├── tools/               # selftest, repair_cases, ui_sweep, check_public_safe, COM probes, packagers
├── docs/                # Technical docs & three calculation manuals
├── samples/             # Sanitized offline demo snapshot
├── datasets/            # Built-in engineering parameter tables (numeric only) + provenance
└── data/ / model/ / standards/  # [Local only, git-ignored] DB, models, and self-supplied standards
```

| Command | Description |
| :--- | :--- |
| `python -m app.cli --list` / `--read` / `--cases` / `--show N` | Headless CLI to list models, capture, and inspect cases |
| `python -m tools.selftest [--db data/cases.db]` | Run 1,800+ offline self-tests and DB consistency checks |
| `python -m pytest tests/ -q` | Run pytest suite (filterable by domain or `-k`) |
| `python -m tools.repair_cases [--apply]` | Recompute legacy cases offline (dry-run by default) |
| `python -m tools.balance_report --case N` / `make_pipe_schedule --case N` | Export balance reports or pipe schedule from CLI |
| `python -m tools.check_public_safe` / `node tools/check_render.mjs` | Pre-release secret scanner / frontend render regression |
| `python -m tools.build_exe` / `python -m tools.make_release` | Package desktop build and release archives |

</details>

---

## Recent Releases

**Latest: [v1.11.1](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.11.1)** (Full history and binaries on [Releases](https://github.com/DonkeyHeng/Casebook/releases))

- **v1.11.1**: L2 heat-exchanger geometry verdict badges now reveal their rationale on hover / focus—the backend adds `reasons` with severity level, reason code and actual-vs-allowable values (grouped into failed checks, capped conclusions, hints and missing data), and the UI renders them in a tooltip; old caches with only `notes` fall back to plain text. Verified: `pytest` 170, `selftest` 1878, `check_render` 315.

- **v1.11.0**: Pipe and heat-exchanger sizing tables are now **bundled and zero-config**—compact numeric extracts of GB/T 17395-2024 Tables 1 & 4, GB/T 20801.1-2025 Table B.1, and the GB/T 28712.2-2023 exchanger series live under `datasets/` (numbers only, no standard text). Loading is two-tier (built-in → user): imports override matching primary keys without wiping built-ins. Added `data-manifest.md`/`sources.json` provenance and `DISCLAIMER.md`. Verified: `pytest` 170, `selftest` 1868, `check_render` 302.

- **v1.10.1**: Utility-side heat exchange no longer stops at missing data. The reader now keeps `UTILITY_TYPE` and utility inlet/outlet enthalpies; sensible-heat cp is back-calculated from the measured Δh/ΔT, λ/μ/ρ come from a built-in saturated-water table, and isothermal steam uses a Nusselt condensation film coefficient (result capped at reference). Utility duty flow is derived from $|Q|/|\Delta h|$ instead of the header circulation rate; older snapshots without enthalpy keep the previous fallback. Verified: `pytest` 167, `selftest` 1854, `check_render` 302.

- **v1.10.0**: Unified 9 heat-exchanger property-gap codes (block / warn / info) with cached `unit_gaps` and 4-sheet EDR export (`EDR物性`); added GB 50235-2010 §8.6 piping pressure testing, thin-wall yield checks, and `V18–V22`. Verified: `pytest` 166, `selftest` 1837, `check_render` 302.
- **v1.9.1**: Fixed vacuum design external pressure at 1.0 bar aligned with `-0.1` model codes; unified manual versioning and documentation.
- **v1.9.0**: Completed piping strength basis—welded pipe $\varphi=0.85$ & GB/T 709 tolerance, temperature-interpolated vacuum modulus (`V16`), liquid static head, manual design pressure, and weld inspection check (`V17`).

---

## Contributing, Contact & Acknowledgements

Issues and Pull Requests are welcome. Please read [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md) and [`docs/conventions.md`](docs/conventions.md), keep all gates green (`ruff check .`, `ruff format --check .`, `pytest`, `python -m tools.selftest`, `node tools/check_render.mjs`, plus `tools.check_public_safe`), and **never commit `.apw`/`.bkp` models, copyrighted standards, or `data/`**. Report vulnerabilities privately via [`.github/SECURITY.md`](.github/SECURITY.md).

- **Contact**: QQ `2655972249` / WeChat `User_DonkeyHeng` (GitHub Issues preferred)
- **License**: [Apache License 2.0](LICENSE)
- **Acknowledgements**: The molar-flow self-check criterion (v1.7.1) was inspired by [kingsAir/cad-pfd-drafting](https://github.com/kingsAir/cad-pfd-drafting) (criterion only, no code copied). Thanks also to everyone sharing Aspen COM automation insights.

---

## Data & Engineering Disclaimer

> The built-in parameter tables are public technical values compiled solely to run engineering calculation logic and for learning/exchange. They contain no standard text or copyrighted figures, cannot replace the currently valid official standards, and must not be used as the basis for actual engineering design, construction drawings, or safety verification. Always refer to the officially published, currently valid standards.

See [`DISCLAIMER.md`](DISCLAIMER.md) and [`datasets/data-manifest.md`](datasets/data-manifest.md) for the full terms, data scope, and merge rules.