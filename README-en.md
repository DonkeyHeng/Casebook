# Casebook

<img src="assets/app-icon_256.png" width="96" align="right" alt="Casebook Icon">

**A local engineering data workbench that turns Aspen Plus simulation results into searchable, comparable, and exportable deliverables.**

With an active Aspen Plus simulation open, click **"Read Current Case"** to inspect process-wide streams, equipment blocks, tray-by-tray column profiles, and interactive flowsheet topologies in a local web UI—complete with **multi-case comparison**, **pipe and pump sizing assistance**, **one-click material & energy balance reports**, and **structured AI-ready exports**.

[简体中文](README.md) | **English**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![Version: v1.10.0](https://img.shields.io/badge/version-v1.10.0-0F766E)](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.10.0)
[![Install Guide](https://img.shields.io/badge/Install%20Guide-docs%2Finstall.md-4D6BFE)](docs/install.md)

> **Disclaimer & Privacy Notice**
> 1. **Sample Data**: The bundled sample database originates from the author's personal coursework and competition designs (sanitized). It is provided solely to demonstrate UI features and diagnostic capabilities, may contain engineering inaccuracies, and **must never be used as a basis for actual engineering design**. Always rely on your own validated models.
> 2. **Software & Standards Licensing**: Casebook is an independent open-source utility unaffiliated with AspenTech. It does not bundle Aspen Plus software or copyrighted national standard texts (GB/T). A valid Aspen Plus license is required for live COM extraction.
> 3. **Network & Privacy**: All case snapshots, standard lookup tables, and configurations are stored locally under `data/` and are **never uploaded to the cloud**. The only outbound network action in the entire application is the manual **"Check for Updates"** button in the sidebar, which sends a single `HEAD` request to `github.com` to read the latest release tag without transmitting local data or downloading/overwriting files.

---

## Pain Points & Design Principles

While Aspen Plus excels at process simulation, **data inspection, anomaly tracing, and report compilation** remain tedious: checking stream compositions, comparing duties across cases, and compiling column profiles often require manual cell-by-cell copying. When convergence warnings or block errors occur, diagnostic messages are scattered across convergence blocks, unit messages, and tear streams, making it difficult to tell at a glance whether a run is trustworthy and which streams are affected.

Casebook is built on four core principles:

- **Non-Intrusive Read-Only Attachment**: Connects directly to an already open Aspen Plus document via Windows COM file monikers, calling only `FindNode` and `.Value`. It never spawns a new session, consumes an extra license seat, or modifies/re-runs/saves your simulation file.
- **Local Snapshots & Content-Hash Identity**: Every read appends a new immutable snapshot to a local SQLite database (`data/cases.db`) without overwriting history, identifying models via `sha256` file content hashes so manual engineering inputs carry over cleanly across cases without cross-model contamination.
- **Strict Null-Safety—No Guessing**: Unit conversions are evaluated per field from each node's native `UnitString`. Unrecognized units or missing properties (such as vapor pressure $p_v$) are left blank and flagged in diagnostics rather than substituted with `0` or heuristic guesses.
- **Fact-Based Diagnostics with Explicit Boundaries**: Automatically performs three-state convergence judgment, downstream/upstream error impact tracing, equipment-wide enthalpy balance checks, and code validations (`V1–V13`), reporting objective engineering facts alongside transparent calculation scopes and limitations.

---

## Quick Start

### 1. Download & Launch

| Method | Steps |
| :--- | :--- |
| **Standalone Windows Bundle (Recommended)** | Download `Casebook-windows-x64.zip` (~40 MB) from [Releases](https://github.com/DonkeyHeng/Casebook/releases), extract the `Casebook` folder, and double-click `Casebook-Desktop.exe`. It opens in its **own window (WebView2)** and does not rely on your browser. |
| **Run from Source (Python 3.10+)** | Clone or download the repository and double-click **`start.cmd`** in the root folder (checks dependencies, starts the local server, opens the app window, and stops the server when the window closes). |
| **Troubleshooting** | Refer to **[docs/install.md](docs/install.md)** (plain-text version in [`docs/install-text.txt`](docs/install-text.txt)). |

**Launch via CLI:**
```bash
git clone [https://github.com/DonkeyHeng/Casebook.git](https://github.com/DonkeyHeng/Casebook.git)
cd Casebook
python -m pip install -r requirements.txt
python -m app.api   # Automatically opens the app window (default: [http://127.0.0.1:8000](http://127.0.0.1:8000))
```

### 2. Three-Step Workflow

1. **Run Simulation**: Open your `.apw` model in Aspen Plus and complete a simulation run.
2. **Read Case**: Click **"Read Current Case"** in the Casebook sidebar and wait for the staged progress bar to finish (~15–40 s for 100 streams).
3. **Inspect & Export**: Browse streams, equipment tabs, flowsheets, pipe sizing, or balance reports in the sidebar; export multi-sheet Excel workbooks, Word reports, or AI analysis packages from the top toolbar.
   > *Tip: Before using Pipe Sizing for the first time, click **"Standard Tables"** in the top-right corner of the Piping page to import your self-supplied GB/T CSV tables (see FAQ #3). Custom material and corrosion allowance rules can be configured under **"Piping Classes"**.*

### 3. Offline Demo (No Aspen Plus Required)

On first launch, the local database is empty and the home page displays an onboarding prompt. The repository bundles a sanitized real-world abnormal simulation snapshot (**121 streams, 77 blocks, 214 connections, 401 column stage rows, and 7 pumps**, featuring a dry tray in `T0202` and component non-convergence in `T0205`):

- **Using the desktop bundle**: Double-click `Casebook-Desktop.exe` and click **"Load Sample Case"** on the home screen (or run `Casebook-Desktop.exe --sample`). Any existing database is safely backed up to `cases.db.bak`.
- **Using Source Code**:
  ```bash
  cp data/cases.db data/cases.local.db   # Back up existing local data if present
  cp samples/case-23-error.db data/cases.db
  python -m app.api
  ```
  *See [`samples/README.md`](samples/README.md) for sample details.*

---

## Architecture & Feature Overview (8 Layers · 61 Capabilities)

Casebook spans an end-to-end **Read → Store → View → Compute → Report → Export → Operate → Verify** architecture, with all views and exports driven from a single local data source:

| Layer | Scope | Core Responsibility |
| :--- | :--- | :--- |
| **1. Data Acquisition & Judgment** | Read-only COM attachment, full-flow extraction, background progress, unit normalization, three-state judgment, error impact tracing | Answers *"Where does the data come from, is it trustworthy, and which streams are affected by errors?"* |
| **2. Local Storage & Identity** | SQLite multi-case snapshots, `sha256` model content hashing, offline historical recomputation & migration | Answers *"Where is data stored, how are models isolated across cases, and how do old cases upgrade?"* |
| **3. UI Exploration & Visualization** | Home summary cards, stream & composition drawers, 9 equipment-family tabs, column profiles, interactive flowsheet, multi-case comparison | Answers *"How can engineers inspect flowsheets and pinpoint anomalies quickly?"* |
| **4. Engineering Calculations** | Pump parameters & $\text{NPSH}_a$, design head & line friction, pump selection ledger, 10-step pipe sizing, `V1–V13` code checks | Converts raw simulation outputs into transparent sizing parameters and code validation findings |
| **5. Balances & Reports** | Process section (battery-limit) confirmation, two-tier mass balance checks, energy summary, dual-volume Word reports | Produces print-ready Material & Energy Balance reports aligned with engineering documentation standards |
| **6. Exports & Integration** | 7/8-sheet Excel workbook, family-specific Excel export, AI analysis pack (`.zip`), 10-column pipe schedule Word, CLI interface | Supports archival deliverables, spreadsheet workflows, and LLM-assisted pump selection/analysis |
| **7. Runtime & Security** | Zero-build HTTP server, localhost request guards, single-source versioning & manual update check, path isolation, browser single-file and desktop onedir packaging | Ensures safe local execution, zero cloud leakage, and lossless upgrades |
| **8. Tooling & Quality Assurance** | 1,700+ automated self-tests (including COM node-tree fixture replay), headless dual-theme UI sweep, pre-release secret scanner, Aspen COM probes, column diagnostics | Verifies calculation/judgment changes offline and prevents accidental data leaks before release |

### Key Capabilities in Detail

#### Data Acquisition, Diagnostics & Storage
- **Background Extraction with Live Progress**: Dedicated worker threads initialize COM independently and extract data in stages (`Streams → Blocks → Judgment`), reporting live object counts and current tags (~15–40 s for 100 streams; ~76 s for 1,000 streams).
- **Unit Normalization & Gap Diagnostics**: Normalizes values to `℃ / bar / kg·h⁻¹ / kmol·h⁻¹ / m³·h⁻¹ / kW / m²` while preserving raw Aspen values and `UnitString` metadata. Unrecognized units remain blank and are explicitly itemized in completion banners and exports.
- **Single-Entry Three-State Judgment & Impact Analysis**: Consolidates run status codes, block-level `BLKSTAT`, and tear-stream status into `OK / Warning / Error` verdicts with raw Aspen diagnostic messages (non-converged runs are stored and highlighted in yellow, and excluded from default comparisons/statistics). Automatically traces block errors across the process topology to flag affected inlet/outlet streams as unusable.
- **Equipment-Wide Enthalpy Balance Self-Check**: Evaluates $\Delta H = \Sigma H_{\text{out}} - \Sigma H_{\text{in}}$ per equipment family—heaters/flash drums against heat duty (`1%` relative AND `0.5 kW` absolute tolerance), two-stream heat exchangers on the cold side, pumps/compressors via $\Delta H / W_{\text{shaft}}$ ratios, columns against `Q_cond + Q_reb`, reactors against heat of reaction, and adiabatic units against `0.5%` of max stream enthalpy.
- **CAS Component Registry & On-Demand Composition**: Parses `COMPONENTS MAIN` and `DSET CASN` directly from model files to index components by CAS number (preventing ID mismatches across models), displaying bilingual labels (`Chinese Name + CAS`) with manual entry for custom components. Stream compositions load on demand (~264 ms per stream, 54 COM calls) and cache locally, or can be read in bulk via the *"Read all stream compositions"* toggle.
- **Content-Hash Identity & Offline Migration**: Identifies models by file `sha256` hash to safely inherit manual $p_v$ entries and section boundaries across runs. When rules evolve, `python -m tools.repair_cases --apply` recomputes verdicts, enthalpy checks, and derived parameters offline without re-opening Aspen.

#### Visualization & Multi-Case Comparison
- **Nine Equipment-Family Tabs**: Groups dozens of Aspen block types into **Columns, Heat Exchangers, Separators, Reactors, Pumps, Turbines, Fluid Movers, Mixers/Splitters, and Others** (distinguishing pumps `P*` from turbines `K*`), sorted by `Error → Warning → OK` by default.
- **Tray-by-Tray Column Profiles & Interactive Flowsheet**: Displays interactive temperature, pressure, vapor/liquid flow, and duty profiles synchronized with tray data tables to spot dry trays or temperature jumps. Auto-generates layered process topologies with zoom/pan, two-hop upstream/downstream focus, keyboard shortcuts (`+ / − / 0 / Esc`), and vector **SVG** / high-DPI **PNG** export.
- **Multi-Case Comparison**: Compares any two historical cases side by side (`Base / Compare / Delta`) by stream or block, highlighting status transitions and enthalpy balance changes while leaving missing entries blank rather than zero-padded.
- **Themes & Accessibility**: Supports System / Light / Dark themes, persistent window geometry, automatic server shutdown on window close, ARIA landmarks, arrow-key table scrolling, and `Esc` focus restoration.

#### Engineering Calculations (Pumps & Piping)
- **Pump Parameters & $\text{NPSH}_a$**: Extracts flow, head (`HEAD_CAL` preferred), efficiency, shaft power, viscosity, and nozzle conditions; computes available $\text{NPSH}_a = (p_{\text{in}} - p_v)\times 10^5 / (\rho g)$ independently (ignoring unreliable native `NPSH-AVAIL` values and skipping two-phase inlets with explanations) and matches suggested motor ratings (shaft power ÷ transmission efficiency — direct drive `1.0` — × `1.10` margin; `0.95` applies only when `ELEC_POWER` has to be folded back to shaft power). Vapor pressure $p_v$ supports automatic extraction (compatible with V11 and V12.1+ layouts), manual entry, and cross-case inheritance.
- **Design Head, Line Friction & Selection Ledger**: Separates Aspen pressure-rise head from **Design Head** $H = \Delta p/(\rho g) + \Delta Z + \Sigma h_f$ and rounded selection head $\lceil 1.1 H \rceil$. Pulls pipe ID from the Piping module and inlet viscosity to compute friction loss $\Sigma h_f$ via Colebrook iteration, Gu Yuzhen correlation, or manual $\lambda$. The Selection Ledger persists user-chosen pump models, materials, motors, and $\text{NPSH}_r$ while dynamically re-evaluating adequacy against the active case.
- **Vendor Lookup & AI Pump Selection Prompt**: Provides one-click vendor catalog launch (sending zero local data), clipboard parameter copy, and a unified **AI Pump Selection Prompt** shared across the UI button, family Excel sheet, and AI pack (`pump_prompt.md`).
- **10-Step Pipe Sizing & `V1–V13` Code Checks**: Executes phase detection → service code → velocity selection → ID sizing & DN rounding (`DN15–DN1000`, welded pipe above `DN600`, `5%` tolerance at `DN1000`) → design P/T (`T_op + 20 ℃` when at or above 0 ℃, `−20 ℃` when below 0 ℃; `-H` insulation at or above `65 ℃`, `-C` cold insulation for cryogenics) → allowable stress lookup → GB/T 20801.1-2025 6.6.1.2 pressure wall thickness + corrosion allowance, mill tolerance, and process minimum thickness floor → HG/T 20519.6 piping class code. Runs **`V1–V13` engineering checks** covering pump suction/cavitation limits, vacuum (`< 95 kPa` abs) external buckling screening, two-phase homogeneous dynamic head limits & stratified flow warnings, high-P/T stainless steel `R1E` upgrades, non-standard tags, and zero-flow lines.

#### Material & Energy Balances & Multi-Format Exports
- **Process Battery Limits & Two-Tier Mass Balance**: Infers draft process sections from equipment tag prefixes; once confirmed by the engineer, validates both **Battery-Limit Mass Balance** ($\Sigma \text{In} = \Sigma \text{Out}$ per section, primary table) and **Block-Level Mass Balance** (auxiliary table) at `0.5%` relative tolerance (exempting trace flows `< 1 kg/h`), generating stream-column wide tables and annualized summaries (`8,000 h/a`, `t/a`).
- **Dual-Volume Word Balance Reports**: Exports standalone `.docx` reports for **Material Balance** (cool blue theme) and **Energy Balance** (warm brick-red theme), each with independent cover pages, TOCs, headers/footers, three-line tables, light-red highlighting for out-of-tolerance rows, and figure placement notes.
- **Versatile Export Formats**:
  - **Full Excel Workbook**: 7 worksheets (`Summary, Streams, Blocks, Pumps, Connections, Column Profiles, Pipe Calculation Sheet`, plus `Unsized Streams` when applicable).
  - **Equipment-Family Excel**: Matches the active UI tab columns; Pump export includes full selection columns plus an `AI Pump Prompt` worksheet.
  - **10-Column Pipe Schedule Word**: Formatted to design-institute appendix standards with a dedicated `Verification Remarks` column (`--audit` CLI flag prints item-by-item check details).
  - **AI Analysis Pack (`.zip`)**: Bundles `README.md` (data dictionary & run summary), `metrics.csv`, `streams.csv`, `blocks.csv`, `case.json`, plus conditional `column_profiles.csv`, `composition.csv`, `pumps.csv`, `pump_prompt.md`, and `pipe_schedule.csv`—strictly preserving empty strings for nulls and original Aspen units for full auditability.

---

## Engineering Scopes & Known Limitations

When referencing Casebook outputs in coursework, competitions, or engineering studies, keep the following boundaries and prerequisites in mind:

- **Read-Only Analysis Tool**: Does not perform closed-loop flowsheet optimization or write parameters back to Aspen Plus.
- **Prerequisites**:
  - Pipe sizing requires importing three user-supplied CSV tables extracted from **GB/T 17395-2024** and **GB/T 20801.1-2025**;
  - Pump $\text{NPSH}_a$ requires configuring a `pv` property set in Aspen Plus (or entering $p_v$ manually in the UI);
  - Component mass flows in Material Balance reports require checking *"Read all stream compositions"* prior to extraction (otherwise molar flows are reported).
- **Pipe Sizing Boundaries**: Supports nominal diameters up to **DN1000** (larger streams are flagged for parallel lines or custom design). Vacuum buckling (`V11` / `V16`) is an **elastic-buckling pre-screen, not a formal construction-drawing check**, and does not replace external-pressure vessel or pipe stress analysis; above 300 °C use the GB/T 150.3 chart method. Friction head loss $\Sigma h_f$ is evaluated per pump suction/discharge circuit only, **not as a plant-wide hydraulic balance**. Pressure testing per GB 50235-2010 §8.6 covers above-ground steel / non-ferrous piping only — **buried, cast-iron and jacketed piping are not covered** — and the low-point static head uses a single pipe segment's liquid column. Two-phase sizing uses an `8 m/s` baseline velocity plus homogeneous dynamic head limits, yielding conservative diameters.
- **Pump Selection Boundaries**: Computes system-available $\text{NPSH}_a$ only; vendor-required $\text{NPSH}_r$ must be obtained from manufacturer curves and entered into the selection ledger (default `0.5 m` margin). Suggested motor sizes are rounded up from standard engineering motor ratings (shaft power ÷ transmission efficiency × `1.10` margin) and are not mandatory code selections; reverse-operation pumps (`shaft power ≤ 0`) are excluded from motor matching.
- **Validation Coverage**: COM extraction and pump calculations have been verified against Aspen Plus V15 under `MET` / `METCBAR` unit sets; `ENG` unit conversions are derived by definition and have not yet been tested on a live `ENG` model.

---

## System Requirements & Local Data Governance

### Runtime Environment
- **Operating System**: Windows 10 / 11 (requires Windows COM; macOS and Linux are not supported).
- **Simulation Software**: Aspen Plus **V15** (tested release; node paths compatible with V11 / V12.1+ layouts), licensed separately.
- **Desktop Session**: Must run inside an **interactive local desktop session** at the **same privilege level** (standard vs. administrator) as Aspen Plus.
- **Browser**: Modern Chromium-based browser (Edge / Chrome; zero-build frontend, no Node.js required).

### Local Data & Security Guards
- **Path Isolation**: Read-only web assets are separated from writable user data under `data/` (`data/cases.db`, standard CSVs under `data/preview/std/docx/`, piping classes under `data/config/piping-classes.json`, and sections under `data/config/sections.json`). **All `data/` files are git-ignored—preserve `data/` when upgrading.**
- **Local Server Hardening**: Binds exclusively to localhost, enforces `Host` allowlisting against DNS rebinding, requires custom headers and `Origin` checks on state-mutating requests, and caps payload sizes (`256 KB` for JSON, `16 MB` for standard table imports) so malformed requests never wipe user configurations.

---

## Frequently Asked Questions (FAQ)

<details>
<summary><strong>1. "Read Current Case" fails to connect to Aspen Plus</strong></summary>

Check the following three items in order:
1. Ensure Aspen Plus is open with a simulation file (`.apw` / `.bkp`) loaded.
2. Ensure both programs run in an interactive local Windows desktop session (not a restricted sandbox or isolated remote session).
3. Ensure Casebook and Aspen Plus run at the same privilege level (do not run one as Administrator and the other as a standard user).
You can also run `python tools/probe_aspen.py` to diagnose COM moniker visibility.
</details>

<details>
<summary><strong>2. Why do stream compositions load only when clicked?</strong></summary>

Reading full stream composition (vapor/liquid mole fractions plus component mass flows) requires 54 COM calls per stream; reading 121 streams upfront increases capture time from seconds to tens of seconds. Casebook therefore loads compositions on demand (~264 ms first click, 0 ms cached).
- **Tip**: To include component mass flows in Material Balance reports, check **"Read all stream compositions"** beneath the sidebar read button before capturing, or run `python tools/fill_composition.py` while Aspen remains open.
</details>

<details>
<summary><strong>3. Why does Pipe Sizing report "Standard tables not loaded"?</strong></summary>

Pipe sizing relies on pipe OD/wall-thickness series from **GB/T 17395-2024** (Tables 1 & 4) and allowable stresses from **GB/T 20801.1-2025** (Table B.1). **Because national standard texts are copyrighted, these tables are not distributed with the repository or installer.**

**Three-step setup:**
1. Prepare three UTF-8 CSV files from your licensed standard texts: `t1-17395-table1.csv`, `t4-17395-table4.csv` (requiring `D_mm`, `S_mm` columns), and `t3-20801-tableB1.csv` (requiring `标准`, `牌号`, and `许用应力_<temp>` columns).
2. Click **"Standard Tables"** in the top-right corner of the Piping page and import the CSVs. Casebook validates schemas/row counts and hot-reloads them atomically without requiring a restart. Unsure about column names? The dialog offers **"Download CSV template"** (`samples/pipe-standards-template/`, headers plus 2 fictional rows only — not importable as-is) and **"Copy filling prompt"**.
3. See [`docs/pipe-standards-index.md`](docs/pipe-standards-index.md) for clause/page indices and [`docs/pipe-standards-extract-prompt.md`](docs/pipe-standards-extract-prompt.md) for table extraction prompts.
</details>

<details>
<summary><strong>4. Why are pump parameters or NPSHₐ shown as `—`?</strong></summary>

- **Entire table blank**: Likely an older snapshot captured before pump extraction was added; re-read the case or run `python -m tools.repair_cases --apply` to recompute from stored raw values.
- **Only $\text{NPSH}_a$ blank**: Requires inlet bubble-point vapor pressure $p_v$ (`PBUB`). Enter it manually in the table (or inherit it from an earlier case of the same model), or configure a `pv` property set in Aspen Plus including `PL` and `PBUB` and enable it in stream report options (see [`docs/pump-selection-plan.md`](docs/pump-selection-plan.md) §3.6).
- **Two-phase pump inlet**: Cavitation formulas do not apply to two-phase suction; Casebook automatically skips $\text{NPSH}_a$ and explains why in the tooltip.
</details>

<details>
<summary><strong>5. Why is the selected pipe wall thicker than the hoop-stress formula value?</strong></summary>

After computing pressure-retaining thickness per GB/T 20801.1-2025 6.6.1.2 and adding corrosion allowance and negative mill tolerance, Casebook enforces a **process minimum wall thickness floor** (stiffness-based tiers, not standard values: `2.0 mm` for `DN10–25`, `3.0 mm` for `DN32–100`, `3.5 mm` for `DN125–150`, `4.5 mm` for `DN200–300`, `5.5 mm` for `DN350–600`, `10 mm` for `DN700–1000`) to ensure weldability and mechanical rigidity. Enable **"Show Calculation Details"** on the Piping page to inspect every intermediate thickness column.
</details>

<details>
<summary><strong>6. Other Questions (Material Selection, Default Velocities, Non-Converged Runs)</strong></summary>

- **Does Casebook auto-select pipe materials?** No. Corrosivity depends heavily on concentration, trace impurities (e.g., chlorides), and temperature. Casebook applies the material and corrosion allowance rules you define in `data/config/piping-classes.json` (defaulting to `S30408` when unconfigured). Available grades follow the imported Table B.1 — whatever grades you load become selectable, not just the five built-in ones.
- **Can default velocities be changed?** Yes, adjust them live in the top parameter bar of the Piping page (defaults: liquid `1.5 m/s`, gas `15 m/s`, two-phase `8 m/s`, pump suction `0.8 m/s`).
- **Can non-converged simulations be imported?** Yes. They are saved to the database with yellow/red warning banners, isolated from default statistics/comparisons, and retain all raw Aspen error text and stream impact flags.
</details>

---

## Repository Structure, CLI Reference & Documentation

```text
Casebook/
├── start.cmd            # Windows launcher (checks environment, starts server, opens app window)
├── requirements.txt     # Python dependencies (pywin32, openpyxl, python-docx, websocket-client)
├── app/                 # Core source: aspen (COM), store (SQLite/impact), design (engines), api (HTTP), web (UI), cli
├── tests/               # Regression suite (pytest): judgment, enthalpy balance, pipe sizing, pump, HTTP, DB consistency
├── tools/               # Maintenance & QA: selftest entry, repair_cases, ui_sweep, check_public_safe, COM probes, packagers
├── docs/                # Technical docs (installation, HTTP API, Aspen field maps, sizing/balance specs, UI style)
├── samples/             # Sanitized offline abnormal simulation snapshot for demo & testing
├── assets/              # Application icons and static resources
├── standards/           # [Local only] Self-supplied GB/T standard PDFs (git-ignored)
├── model/               # [Local only] Personal Aspen simulation models (git-ignored)
└── data/                # [Local only] SQLite database, imported CSV standards, and JSON configs (git-ignored)
```

### CLI Tools Quick Reference

| Command | Description |
| :--- | :--- |
| `python -m app.cli --list` / `--read` / `--cases` / `--show N` | Headless CLI to list open Aspen models, capture the active case, or inspect saved cases (supports `--composition`) |
| `python -m tools.selftest [--db data/cases.db]` | Runs **1,700+** automated self-tests (including `--db` database consistency checks), no Aspen or internet required |
| `python -m pytest tests/ -q` | The same suite under pytest (cases live in `tests/`: run one domain at a time, filter with `-k`) |
| `python -m tools.repair_cases [--apply]` | Recomputes verdicts, enthalpy checks, and derived parameters offline after rule updates (dry-run by default) |
| `python -m tools.balance_report --case N` | Batch-generates Material & Energy Balance Word reports for case `N` from the command line |
| `python -m tools.make_pipe_schedule --case N [--audit]` | Exports the 10-column Pipe Selection Schedule `.docx` (`--audit` prints itemized engineering checks) |
| `python tools/fill_composition.py` / `python -m tools.column_diag` | Batch-fills stream compositions while Aspen stays open / diagnoses column temperature jumps, flow oscillations, and dry trays |
| `python -m tools.ui_sweep` / `python -m tools.check_public_safe` | Headless Chromium Light/Dark UI sweep across all tabs / pre-release secret and internal-path scanner |
| `python -m tools.build_exe` / `python -m tools.make_release` | Packages a browser single-file build or a desktop onedir build, then generates source + Windows release archives with SHA-256 hashes |

### Documentation Index
- **Getting Started**: [`docs/install.md`](docs/install.md) (Installation & Troubleshooting) · [`docs/README.md`](docs/README.md) (Documentation Index)
- **Engineering Methods**: [`docs/pipe-selection-plan.md`](docs/pipe-selection-plan.md) (Pipe Sizing) · [`docs/pump-selection-plan.md`](docs/pump-selection-plan.md) (Pump & $\text{NPSH}_a$) · [`docs/balance-report.md`](docs/balance-report.md) (Balance Reports)
- **Calculation Manuals**: `docs/casebook-pipe-calc-manual.docx` (Pipe Sizing Manual) · `docs/casebook-pump-calc-manual.docx` (Pump Manual) · `docs/casebook-hx-calc-manual.docx` (Heat Exchanger Manual) — each rendered from the same-named `.md` beside it. In the app, the manual button on the Pipes / Pumps pages and the Heat page serves these three Word files directly (bundled in the desktop build; `GET /api/manuals/pipe.docx`, `GET /api/manuals/pump.docx`, `GET /api/manuals/hx.docx`)
- **Standards & Interfaces**: [`docs/pipe-class-codes.md`](docs/pipe-class-codes.md) (HG/T 20519.6 Codes) · [`docs/aspen-field-map.md`](docs/aspen-field-map.md) (Aspen Field Paths) · [`docs/api.md`](docs/api.md) (Local HTTP API)
- **Contributor Guides**: [`app/README.md`](app/README.md) (Module Layering) · [`docs/ui-style.md`](docs/ui-style.md) (UI Guidelines) · [`docs/conventions.md`](docs/conventions.md) (Project Conventions)

---

## Release History

**Latest Release: [v1.10.0](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.10.0)** (See [Releases](https://github.com/DonkeyHeng/Casebook/releases) for binaries and full changelogs)

- **v1.10.0 (Deeper Heat-Exchanger Property Gaps & Piping GB 50235 Pressure Testing)**: Heat-exchanger property gaps are now nine stable codes (`CP_MISSING`, `CP_MOLAR_NO_MW`, `CP_DERIVED_ONLY`, `K_MISSING`, `K_UNIT_GAP`, `MU_MISSING`, `RHO_MISSING`, `VOL_FLOW_MISSING`, `PROP_NOT_READ`) in three levels (block / warn / info), consumed identically by page hints, the L2 verdict and the EDR export; unit gaps are cached in `hx_props.unit_gaps`, so "λ missing" and "λ unit unrecognised" no longer collapse into one message. The EDR checklist grows from three to four sheets with a new `EDR物性` sheet (12 columns, two rows per unit), and the process sheet appends density, property source and gap count without reordering the first three sheets; the gap count covers block + warn only, while surface tension and latent heat are tagged `PROP_NOT_READ` and not counted. On the piping side, GB 50235-2010 §8.6 pressure testing and yield checks are added: hydraulic 1.5×P_d corrected by [σ]_T/[σ]_t (capped at 6.5); pneumatic 1.15×P_d allowed only up to P_d = 0.6 MPa unless the designer/owner confirms (V19 error and no value otherwise; cast iron is barred by V20); vacuum 0.2 MPa; thin-wall σ = P_T(D−t)/(2t) is clamped to 2t·ReL/(D−t) when it exceeds ReL; the low-point pressure is compared with the room-temperature PN rating, and checks V18–V22 are added. Results go to the check-remarks column, while buried / cast-iron / jacketed piping remain marked "not covered". Measured: `ruff check` / `ruff format` clean, `pytest` 166, `selftest` 1837, `check_render` 302, and `check_public_safe` with no findings.

- **v1.9.1 (Vacuum Service Wrap-Up & Documentation Alignment)**: The vacuum-side design external pressure is now a fixed **1.0 bar** (0.1 MPa). The previous `1.01325 − P_op` formula reached 1.01 bar under deep vacuum, contradicting the `-0.1` pressure segment used in the model code to denote external pressure; the code now writes `-0.1` consistently, clearly distinct from a 0.1 MPa internal pressure. Allowable pressure drop is zeroed only when `P_g < 0` (below one atmosphere); low positive-pressure cases between 0 and 1 bar(g) are still scaled normally, and for high-vacuum gas the formula result is flagged as a magnitude-only fallback with a manual-override recommendation. Tube-side assignment must be confirmed and saved in the drawer before a `pass` verdict is possible, with the same hint shown in the UI. Manual style: the cover no longer carries a standalone manual version and instead states "applicable to Casebook v1.9.x"; section 11.1 drops the inaccurate claim that allowable pressure drop varies along the path and adds the deviation bound for large-ΔT gas inlet properties, the friction factor symbol becomes `f_D`, the shell-side Re formula is written with explicit units, and 11.3 drops the unreachable 75 mm tubesheet entry. Documentation: test-scale wording in the READMEs is now order-of-magnitude to prevent drift, `docs/README.md` lists the promo-video brief, and the utility-reading item in heat-selection plan §12 now reads "implemented". Measured: `pytest` 110, `selftest` 1709, `check_render` 216, and `check_public_safe` with no findings all pass.

- **v1.9.0 (Piping Strength Basis: Welded Pipe, Temperature-Dependent External Pressure, Static Head, Manual Design Pressure)**: Welded pipe is no longer fixed at φ=1.0 under a 100% inspection assumption. For DN > 600 or when "treat all as welded" is selected, φ defaults to 0.85 and the negative deviation follows the GB/T 709 steel-plate table by nominal wall thickness (0.3–0.8 mm); seamless pipe keeps φ=1.0 and 12.5%. The vacuum external-pressure modulus now interpolates by material and design temperature (carbon steel 200/175 GPa at 20/300 °C, austenitic stainless 193/172 GPa); above 300 °C the result is flagged inapplicable with new check V16, pointing to the GB/T 150.3 chart method. Calculated pressure now includes a liquid static-head term: ρgh is added only when it reaches 5% of Pd, otherwise it is waived with a note. Design pressure can be entered manually, with the source marked in the calculation report. New V17 prompts confirmation of the inspection ratio for welded pipe, and the piping calculation manual is synchronised to V1–V17. Measured: `pytest` 110, `selftest` 1716, and `check_render` 216 checks pass.

- **v1.8.1 (Heat-Exchanger Dual Channels, Property-Read Fixes, Consolidated Setup UI)**: Heat-exchanger L1 now extracts through two separate channels — process-to-process (HeatX/MHeatX) and process-to-utility (Heater/HeaterX). Heater connections carry an empty side string in Aspen, so their process-side streams were previously missed entirely; they are now classified as the process side. U-value selection follows a four-level order (Aspen design U → user-selected empirical band → band picked automatically from the two sides' phases → back-calculated U as a last reference), with the automatic band labelled "empirical lookup" and its basis recorded; it never feeds the pass/fail verdict. Zero-duty Heaters (|Q| < 1e-3 kW, pressure trim or stream tag points) are excluded from the equipment table. Property reading was corrected against measured Aspen V15 layouts: the phase branch of `MUMX`/`CPMX`/`KMX` sits after `MIXED`, and vapor streams only populate `VAPOR`, so the descent now takes the first branch that actually returns a value; `CPMX` is molar (`cal/mol-K`) and is converted to a mass basis via the stream molecular weight; `HX_UAVD` gained the `kcal/hr-sqm-K` alias (previously the conversion silently returned nothing, leaving 8 HeatX design U values and required areas empty), and older cases can be back-filled offline with `tools/repair_cases`. On the UI side: the three piping and two exchanger standard tables plus the Aspen property-set tutorial were consolidated onto the home page; the equipment table gained inlet/outlet pressure and clickable in/out stream columns, and the heat family is filterable by HeatX/Heater; the column detail became a centered floating window like the pump and exchanger panels. All UI copy and code comments follow the new `docs/conventions.md` §5 (status hints ≤ 25 characters, conclusion first, comments limited to why / standard clause / boundary). Measured: `selftest` 1595 checks and `check_render` 212 checks pass.
- **v1.8.0 (Heat-Exchanger Selection Loop)**: Added the heat-exchanger page and L1 reference results — a shell-and-tube equipment table (duty, self-computed and Aspen LMTD, back-calculated U, required area with margin, design pressure/temperature, allowable pressure drop, fouling resistance, five-state verdicts and blocks), per-item provenance labels, and a 15-column selection schedule export. Utility temperatures are taken from measurement, preset, or manual entry, and missing items stay blank rather than being invented. L2 added geometric pre-selection: the GB/T 28712.2 standard series is imported into versioned directories and switched atomically; standard rows are enumerated and tube/shell hydraulics computed (Dittus-Boelter, Darcy, Kern); nozzles are rounded to a target velocity; five-state verdicts and three-tab EDR input exports were added.

- **v1.7.3 (Calc-Manual Final Review & Boundary Fixes)**: Both calc manuals were re-audited line by line against the current source and rewritten for external readers — implementation-level wording removed, version record condensed, and native Word equation fields restored so the table of contents refreshes in Word. On the engineering side, the Y factor now follows GB/T 20801.1-2025 Table 27 by steel type (ferritic ≤482 °C, austenitic ≤566 °C, with 0.4 kept as a conservative simplification); large-diameter welded pipe wall thickness uses the HG/T 20553-2011 Ia purchase series (6.3–20 mm); Table B.1 allowable stresses are limited to the verified grade set with per-grade row picking; R1E is labeled a project-specific rule, and vacuum external pressure is split into a screening step plus a full-check input table. Three code fixes: the Excel negative-deviation column takes the row's effective C1, a hand-entered p_v of 0 is rejected, and NPSH_a treats p_v ≤ 0 as missing.
- **v1.7.2 (Calc-Manual Review, Wall-Thickness & Material Wording)**: The manuals were rebuilt against the current code: the minimum-wall floor flag is set only when the process floor actually raises the step, missing-wall cases separate "nominal minimum too low" from "net thickness after negative deviation too low", the PN full-step guard warns when it pushes thickness outside the thin-wall domain, chrome-moly heat-resistant grades are no longer silently classified as stainless, and kJ/hr plus lb/(ft·s) conversions were added.

- **v1.7.1 (Molar-Flow Self-Check)**: Added a molar-flow conservation check for non-reactive blocks, catching a class of reading problems that mass conservation cannot see — mass matches exactly while molar flow is on a different basis — and reports the apparent molecular weight at both ends. Reactors and columns are excluded; heat and utility streams are labeled separately. Covered by the offline test suite, no Aspen required.
- **v1.7.0 (Pump Line Sync & Floating Parameter Window)**: Reworked the pump panel into a centered floating window with a pump switcher; detailed parameters and the design-head / selection ledger now sit side by side with aligned table tops. The design head links directly to the suction and discharge streams' sizing results on the Pipes page, keeping DN, velocity, Re, λ and Σhf in sync, while a manual DN stays frozen per line. Panels no longer collapse, the active stream's detail opens by default with its stream number labeled, and measured viscosity renders as a normal black value (only missing readings show "auto"). Saved line inputs remain visible for later editing; stale-version echo and repeated 409s on save are fixed.
- **v1.6.0 (Native Desktop Window & Model-Identity Fix)**: Added a desktop shell `app/desktop.py` built on WebView2 — the app now opens in **its own window with no browser dependency and no console window**; startup/shutdown follows the window lifecycle, logs always go to `data/desktop.log`, geometry is stored in `data/window.json`, in-app exports are written by the host process to `data/exports/` (folder opened automatically) while external links are handed to the system browser, and the bottom-left "Quit" now closes the window right after confirmation. New `--data-dir` flag lets the bundled build and the source build share one `data/` folder (standard tables and case database); a missing standard table now reports "cannot compute ID" instead of silently leaving the pump ID blank. Model identity now falls back between **content hash and file name**, so hand-filled CAS numbers and pump selection records stay attached after the model file is modified. The bundled sample case was refreshed from the latest full-flowsheet read (121 streams / 77 blocks / 214 connections / 401 stage rows / 2178 compositions / 7 pumps with complete $p_v$, 18 component CAS entries) and its machine-specific model hash cleared so the sample stays portable; fixed the empty-state "Load Sample Case" button and the column-name bug in the sample builder.
- **v1.5.1 (Repo-Wide Architecture Refactor & Test Infrastructure, behavior and verdict rules unchanged)**: API routes moved to declarative tables split by domain, export layer extracted to `app/export/`, ten-step pipe sizing split into `app/design/pipe/` submodules, frontend migrated to native ES Modules with six per-page view modules, and regression cases migrated to `tests/` under pytest; CI added `ruff check` / `ruff format` gates plus a frontend module-dependency static check. The standards import page gained "Copy fill-in prompt / Download template CSV" entries and rejects importing the template verbatim; allowed material grades now follow Table B.1 (no longer limited to 5 preset grades); added Aspen COM node-tree fixtures with offline regression so reader node-path drift is caught by tests; probe scripts' `--help` no longer requires pywin32.
- **v1.5.0 (Third-Round Pipe Validation Revisions & Pump Selection Assistance)**: Switched vacuum detection to `< 95 kPa` absolute pressure, added long-cylinder external buckling screening, unified high-pressure/high-temperature stainless steel wall thickness under GB/T 20801.3 (eliminating temperature-thickness inversion), excluded pump discharge lines from cavitation velocity limits, and set thermal insulation threshold at `65 ℃` design temperature; added validation codes **`V10–V14`**, filtered non-material streams, and added a `5%` rounding tolerance at `DN1000`; expanded the Word Pipe Schedule to 10 columns with a dedicated `Verification Remarks` column. On the pump side, fixed bubble-point $p_v$ extraction under Aspen V11 node layouts (`PBUB\MIXED\LIQUID`), added a `Viscosity (cP)` column, and introduced the unified **AI Pump Selection Prompt**.
- **v1.4.0 (Code-Aligned Pipe Sizing & Dual-Volume Balance Reports)**: Derived design pressure from gauge operating pressure, enforced process minimum wall thickness floors, added homogeneous dynamic head limits and upstream liquid ID constraints for two-phase lines, extended nominal diameters to `DN1000` (welded pipe above `DN600`), and appended `-C` suffixes for cryogenic lines. Separated the Pipe Schedule into a standalone 3-line Word appendix, split Material and Energy Balance reports into independent `.docx` volumes, elevated convergence judgment as the home screen's primary focus, added ARIA accessibility landmarks, and introduced manual update checks.
- **v1.3.0 (Design Head, Line Friction & Pump Selection Ledger)**: Persisted pump piping inputs (pipe length, $\Sigma\zeta$, fitting counts, property overrides, $\lambda$ method) and selection ledger entries per model content hash, dynamically recalculating adequacy against the active case; supported Colebrook, Gu Yuzhen, and manual friction factor methods; redesigned the pump drawer into three collapsible panels sharing one scrollbar and added headless UI sweeps plus automatic legacy DB migration.
- **v1.2.1 (Write-Path Hardening)**: Prevented malformed payloads from clearing piping classes, switched sample loading to verified backups with atomic replacement, introduced versioned directory switching for standard tables, rejected `NaN`/`Inf` numeric inputs, and ensured secret-scanner errors fail explicitly.
- **v1.2.0 (Material & Energy Balance Reports)**: Added Word exports for Material and Energy Balance reports with draft section inference, manual battery-limit confirmation, two-tier mass conservation checks, and column/reactor enthalpy balance validation.
- **Early Milestones (Phase 1 & Phase 2)**: Delivered read-only COM attachment, SQLite multi-case storage, stream/9-family block/column profile/flowsheet views, multi-case comparison, baseline pipe sizing, pump $\text{NPSH}_a$ calculations, and Dark Mode.

<details>
<summary><strong>Click to view legacy version mapping (2026-11 version normalization)</strong></summary>

| Legacy Tag | Normalized Tag | Notes |
| :--- | :--- | :--- |
| `v1.0.0` | `v1.0.0` | Retained (initial release under former name) |
| `v1.0.1` | `v1.0` | — |
| `v1.0.2` + `v1.0.3` | `v1.0.1` | — |
| `v1.1` | `v1.1` | Unchanged |
| `v1.2` | `v1.1.1` | — |
| `v1.3` | `v1.1.2` | — |
| `v1.4` | `v1.1.3` | — |

</details>

---

## Contributing & Contact

Issues and Pull Requests are welcome:

1. Read [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md), [`app/README.md`](app/README.md), and [`docs/conventions.md`](docs/conventions.md) before contributing.
2. After modifying judgment rules, unit conversions, or engineering calculations, keep all five gates green: `ruff check .`, `ruff format --check .`, `python -m pytest tests/ -q` (equivalent entry point: `python -m tools.selftest`), and `node tools/check_render.mjs`; run `python -m tools.check_public_safe` before committing.
3. Never commit `.apw` / `.bkp` simulation files, copyrighted GB/T standard PDFs/CSVs, or local `data/` files.
4. Report security vulnerabilities privately via [`.github/SECURITY.md`](.github/SECURITY.md).

- **Contact**: QQ `2655972249` / WeChat `User_DonkeyHeng` (GitHub Issues are preferred for technical discussions).
- **License**: Distributed under the [Apache License 2.0](LICENSE).

---

## Acknowledgements

The criterion behind the molar-flow self-check (v1.7.1) comes from [kingsAir/cad-pfd-drafting](https://github.com/kingsAir/cad-pfd-drafting), which cross-checks readings with the invariant "mass flow ÷ molar flow = average molecular weight" while parsing Aspen backup files, and uses it to verify heater and splitter conservation. Only the criterion is borrowed — no code was copied. Thanks to the author for sharing it.

Thanks as well to the developers and users who publish their experience with Aspen automation and node-path troubleshooting.