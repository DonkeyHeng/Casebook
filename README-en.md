# Casebook

<img src="assets/app-icon_256.png" width="96" align="right" alt="Casebook Icon">

**A local engineering data workbench that turns Aspen Plus simulation results into searchable, comparable, and exportable deliverables.**

With an active Aspen Plus simulation open, click **"Read Current Case"** in the sidebar—or use **"Import Offline Case"** directly below it to load a saved post-run `.bkp` or CSV / ZIP / Excel template—to inspect streams, equipment blocks, tray-by-tray column profiles, and interactive flowsheets in a local window, complete with **multi-case comparison**, **pipe / pump / heat-exchanger sizing**, **dual-volume Word balance reports**, and **Excel / AI-ready exports**.

[简体中文](README.md) | **English**

[![License: Apache 2.0](https://img.shields.io/badge/license-Apache%202.0-blue)](LICENSE)
[![Version: v1.13.1](https://img.shields.io/badge/version-v1.13.1-0F766E)](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.13.1)
[![Install Guide](https://img.shields.io/badge/Install%20Guide-docs%2Finstall.md-4D6BFE)](docs/install.md)
[![Built with DeepSeek Harness](https://img.shields.io/badge/built%20with-DeepSeek%20Harness-4D6BFE)](https://www.deepseek.com/en/harness/)

> **Disclaimer & Privacy Notice**
> - **Sample Data**: The bundled sample database comes from sanitized personal coursework/competition models for demo purposes only—**never use it for actual engineering design**.
> - **Software & Standards**: Unaffiliated with AspenTech. Bundles no Aspen Plus; the built-in parameter tables contain only extracted numeric values—no standard text or copyrighted figures—and never replace the currently valid official standards (see [`DISCLAIMER.md`](DISCLAIMER.md)); use official standards for actual engineering design, construction drawings, and safety checks.
> - **Local Privacy**: All cases, standard tables, and configs stay strictly under local `data/` and are **never uploaded**. At runtime, the only outbound network action is a manual **"Check for Updates"** `HEAD` request to `github.com`.
> - **Development Method**: This project was developed with assistance from [DeepSeek Harness (DSH)](https://www.deepseek.com/en/harness/); the code, documentation, and curation were produced in DSH.

---

## What Problem It Solves

The Aspen Plus interface is built for modeling, not for digging through data: checking stream composition, comparing heat duties between two designs, and putting tray profiles into a report all take cell-by-cell copying. When a flowsheet has errors, messages are scattered across convergence blocks, block messages, and tear streams, so it is hard to tell at a glance whether the result is usable. Casebook turns existing simulation results into clean, uniform, searchable data that works offline:

- Live capture attaches to **an already-open** Aspen instance and reads node values only—no new session, no extra license seat, and no edits, re-runs, or saves of the model; alternatively import saved post-run `.bkp` files or CSV / Excel templates offline
- Stores full-flow readings as local SQLite snapshots, so cases remain viewable and exportable without Aspen
- Converts each field from the native Aspen `UnitString`; unrecognized or missing values stay blank and flagged, never guessed
- Associates cases by model `sha256`, so manual inputs remain traceable and comparable across cases; offline cases also retain source type and file fingerprint metadata

## Features

| Module | What It Does |
| --- | --- |
| Read Current Case | Extracts streams, blocks, connections, and column profiles in background stages into local SQLite; ~15–40 s for 100 streams, with progress and stall hints |
| Import Offline Case | The sidebar import button (below "Read Current Case") accepts post-run `.bkp`, a single CSV, a ZIP with `meta.csv`/`streams.csv`, or a multi-sheet `.xlsx` template; previews stream/block counts, convergence, warnings, and gaps before committing in one transaction, with source badges and null gaps preserved (never zero-filled) |
| Streams & Compositions | Normalizes temperature / pressure / mass flow / molar flow / vapor fraction / volumetric flow; reads compositions on demand with caching (or bulk via the **"Read all stream compositions"** checkbox before capture), with CAS component mapping; clicking a stream row opens a compact floating detail panel |
| Diagnostics | Combines run status codes, `BLKSTAT`, and tear streams into OK / Warning / Error; traces affected streams across the topology; runs equipment-wide enthalpy-balance and non-reactive molar-flow self-checks |
| Equipment Page | Nine tabs—Columns, Heat Exchangers, Separators, Reactors, Pumps, Turbines, Fluid Movers, Mixers/Splitters, Others—sorted by severity by default; columns show tray-by-tray temperature / pressure / vapor-liquid flow curves linked to tables |
| Flowsheet | Auto-layered layout with zoom/pan, two-hop upstream/downstream focus, vector SVG / high-resolution PNG export, and Light / Dark / System themes |
| Multi-Case Comparison | Compares any two cases side by side by stream or block (Base / Compare / Delta); legacy cases can be recomputed offline with `python -m tools.repair_cases --apply` after rule updates |
| Pipe Sizing | V1–V22 checks: phase → velocity → rounded DN15–DN1000 → design temperature/pressure and insulation → GB/T 20801.1-2025 wall thickness and process minimum wall floor → HG/T 20519.6 piping class code; includes vacuum external-pressure elastic buckling pre-screening, liquid static head, two-phase velocity limits, and GB 50235-2010 §8.6 pressure-test and thin-wall yield checks |
| Pump Sizing | Computes available $\text{NPSH}_a$ (default pump-flange basis including velocity head, switchable to upstream liquid-level basis) and suggested motor ratings; suction/discharge line friction (Colebrook / Gu Yuzhen / manual $\lambda$, two-way synced with Piping DN) plus control-valve/equipment pressure-drop inputs; selection ledger checks model completeness, $\text{NPSH}$, and installed motor power together; bundles the public Zhonglian Pump official website catalog by default and also supports importing vendor curve CSVs or Zhonglian official CSV/XLSX to replace it, filling the ledger with source attribution, with Word export (15-column schedule or 12-column initial summary) and identical Excel / AI pack / prompt data; check **"Read pump & heat-exchanger details"** (side checkbox below "Read all stream compositions") before clicking "Read current case" to batch-read all pump fields and heat-exchanger property caches in one pass |
| Heat-Exchanger Sizing | Supports process-process (HeatX) and process-utility (Heater) channels; L1 checks duty, LMTD, required area, and design temperature/pressure (utilities matching Aspen built-in source utilities take source temperatures and nominal pressures, otherwise pressure stays blank; manual pressure input supported, ≤5 °C liquid glides warn instead of blocking); L2 judges all GB/T 28712.2 rows before ranking, checking area with margin, tube/shell pressure drops against allowable values (never passing when missing), 9 standardized property-gap codes, and adopt/export consistency, with 4-sheet EDR and Word export (15-column schedule or 12-column initial summary); four-end properties load on demand and cache locally, or batch-preload by checking **"Read pump & heat-exchanger details"** before clicking "Read current case" |
| Balance Reports | Infers process battery limits for confirmation, runs two-tier mass balance (battery limit + per block, 0.5% tolerance), and exports standalone Material Balance and Energy Balance `.docx` reports |
| Exports | 7–8 sheet Excel workbook (pump sheet includes saved model, quantity, material, installed motor, and overall check), family-specific Excel, 10-column Pipe Schedule Word, Pump Word (15-column schedule or 12-column initial summary (with model and installed motor) via the family toolbar "Export Word" button), Heat-Exchanger Word (15-column schedule or 12-column L1 initial summary), three Calculation Manuals in Word, and AI Analysis Packs (`.zip`) |
| Standard Tables | Common piping and heat-exchanger parameter tables ship with the repository (`datasets/`) and load at startup; the home-page "Standard Tables" dialog imports same-schema CSVs, overriding matching primary keys and appending new rows without wiping the built-ins, with templates and extraction prompts |
| MCP Interface (AI Integration) | Local stdio MCP Server exposing 14 tools (10 read-only / pure-compute tools run directly; live read, import, export, and config writes require host confirmation); source runs can optionally install `requirements-mcp.txt`, and the packaged desktop build `Casebook-Desktop.exe` supports `--mcp` (a self-built `Casebook.exe` supports it too) |

## Requirements

| Item | Requirement |
| --- | --- |
| OS | Windows 10 / 11 |
| Aspen Plus | **Required only for live COM capture**: licensed **Aspen Plus** (verified on V15; compatible with common V11 / V12.1+ layouts), with a finished run. Importing saved `.bkp`, CSV / Excel templates, or the bundled sample does not launch Aspen |
| Python | 3.13+ (source runs only; not needed for the Windows bundle) |
| Dependencies | `pywin32`, `openpyxl`, `python-docx` (`pip install -r requirements.txt` for source runs); optional MCP interface also needs `requirements-mcp.txt`; zero-build frontend, no Node required |
| Session | **Live COM capture** must run in an **interactive local desktop session** at the **same privilege level** as Aspen Plus; offline viewing, offline import, and pure calculations do not require an Aspen session |
| Browser | A modern browser (Edge / Chrome); the Windows bundle embeds a WebView2 window and needs no browser |

## Quick Start

### 1. Download & Launch

| Method | Steps |
| :--- | :--- |
| **Windows Bundle (Recommended)** | Download `Casebook-windows-x64.zip` (see release notes for size and SHA-256) from [Releases](https://github.com/DonkeyHeng/Casebook/releases), extract, and run `Casebook-Desktop.exe` (native WebView2 window, no browser required). |
| **From Source (Python 3.13+)** | Clone the repo and double-click **`start.cmd`** (checks dependencies, launches the window, and stops the server on close). |
| **Troubleshooting** | See **[docs/install.md](docs/install.md)** (plain text: [`docs/install-text.txt`](docs/install-text.txt)). |

```bash
git clone https://github.com/DonkeyHeng/Casebook.git
cd Casebook
python -m pip install -r requirements.txt
python -m app.api   # Opens the app window automatically (default: http://127.0.0.1:8000)
```

### 2. Three-Step Workflow

1. **Prepare a Data Source (either one)**: For live capture, open a model in Aspen Plus and finish a run. For offline import, use a post-run `.bkp` saved from Aspen or a prepared CSV / ZIP / Excel layered template (Aspen does not need to be running).
2. **Read or Import a Case**: Click **"Read Current Case"** in the sidebar for live capture (~15–40 s for 100 streams). For offline import, click **"Import Offline Case"** in the sidebar below "Read Current Case", choose a file (or enter an absolute local path) → review the preview → **"Confirm Import"**. Save `.apw` projects as `.bkp` in Aspen first.
3. **Inspect & Export**: Browse streams, equipment, flowsheets, sizing tabs, or balance reports; export Excel, Word, or AI packs from the toolbar. Source badges distinguish Aspen COM captures from offline imports.
   > *Tip: the parameter tables needed by Pipe and Heat-Exchanger sizing are **bundled** under `datasets/`—no import required. To add exotic materials or company standards, import same-schema CSVs via **"Standard Tables"** (see FAQ 3). Template columns and archive layout are listed in [Installation Guide §5.2](docs/install.md#52-离线导入工况文件).*

## Sample Data

Includes a sanitized full-flowsheet snapshot (main convergence block converged, with non-fatal phase-stability warnings on some columns, overall `warning`; 121 streams, 77 blocks, 214 connections, 401 column stage records, 6 pumps, 18 components, and 2,178 stream-composition rows; see [`samples/README.md`](samples/README.md)):

- **Windows Bundle**: Click **"载入示例工况(无需 Aspen)"** on the empty home screen (or run `Casebook-Desktop.exe --sample`). If cases already exist, loading replaces the current database and backs up the previous one to `cases.db.bak` first.
- **From Source**: Click the same home-page sample button or run `python -m app.api --sample` (back up `data/cases.db` first).

The repository ships no `data/cases.db` (local databases are not committed); an empty database and the "No case yet" home screen on first launch are expected.

## Where the Data Lives

- Case snapshots are stored locally in `data/cases.db` (SQLite) and never uploaded; see [`data/README.md`](data/README.md) for backups and the directory inventory
- Local configuration lives in `data/config/` (`sections.json` for battery limits, `piping-classes.json` for piping classes)
- Imported standard tables live in `data/preview/std/` and `data/preview/hx-std/`; `data/`, `model/`, and `standards/` are in `.gitignore` and not committed
- Source file names/paths, SHA-256 fingerprints, import warnings, and gaps recorded during offline import also stay in the local case database and are never uploaded
- Raw values and units are kept in exports; missing fields stay blank and are counted in the diagnostics

## Documentation

| Document | Contents |
| --- | --- |
| [`docs/install.md`](docs/install.md) | Setup and trial guide (Chinese): Python and dependencies, launch, connecting your own Aspen (read checkboxes and pump/HX Word exports), viewing the UI without Aspen, backup and updates, FAQ |
| [`docs/balance-report.md`](docs/balance-report.md) | Balance report guide: report structure, confirming battery limits, which numbers not to rely on |
| [`docs/README.md`](docs/README.md) | Documentation index: user guide & calculation basis / architecture & development archive |
| [Pipe manual](docs/casebook-pipe-calc-manual.docx) / [Pump manual](docs/casebook-pump-calc-manual.docx) / [HX manual](docs/casebook-hx-calc-manual.docx) | Three calculation manuals: sizing basis, formulas, and examples; exportable from the UI |
| [`app/README.md`](app/README.md) | Code layering and module reference |
| [`docs/conventions.md`](docs/conventions.md) | File naming, directory placement, README and commit conventions |
| [`docs/api.md`](docs/api.md) | Local HTTP API reference (all 79 routes and request-body contracts) |

## Project Structure

<details>
<summary><strong>Expand for Repository Structure & CLI Reference</strong></summary>

```text
Casebook/
├── start.cmd            # Windows launcher
├── requirements.txt     # Python dependencies
├── requirements-mcp.txt # Optional MCP dependency lock file (mcp==2.4.1 full transitive pins)
├── pyproject.toml       # Unified ruff lint/format and pytest configuration
├── package.json         # Declares "type": "module" for Node 20+ ESM loading (zero npm deps)
├── app/                 # Core source: aspen (COM), store (SQLite db package), design, export, services, mcp, api, web, cli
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
| `python -m app.mcp.server [--db path]` / `Casebook-Desktop.exe --mcp` | Start the local MCP stdio server for AI hosts (see `docs/install.md` §10 for host config) |
| `python -m tools.selftest [--db data/cases.db]` | Offline self-test entry (runs full pytest suite when available; `--db` checks a temp copy without touching the source DB) |
| `python -m pytest tests/ -q` | Run pytest suite (filterable by domain or `-k`) |
| `python -m tools.repair_cases [--apply]` | Recompute legacy cases offline (dry-run by default) |
| `python -m tools.balance_report --case N` / `make_pipe_schedule --case N` | Export balance reports or pipe schedule from CLI |
| `python -m tools.check_public_safe` / `node tools/check_render.mjs` | Pre-release secret scanner / frontend render regression |
| `python -m tools.build_exe` / `python -m tools.make_release` | Package desktop build and release archives |

</details>

Every directory has its own README; first-time code readers should start with [`app/README.md`](app/README.md).

## Frequently Asked Questions (FAQ)

<details>
<summary><strong>1. "Read Current Case" (live COM capture) fails to connect to Aspen Plus</strong></summary>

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
- **Effective $\text{NPSH}_a$ basis**: The default `flange` basis uses pump suction line pressure head plus inlet velocity head (inlet pressure is already at the nozzle, so suction losses are not subtracted again). Switching to `surface` requires the upstream liquid-surface absolute pressure `p_surface_bar` and deducts suction elevation and friction from the surface pressure head.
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

<details>
<summary><strong>7. Does "Check for Updates" track Releases or source commits?</strong></summary>

It checks the **latest GitHub Release tag**, not commits on the `main` branch: clicking the button sends one `HEAD` request to GitHub's `/releases/latest`, reads the redirected tag, and compares it with the local version number—nothing is downloaded or installed automatically.
Pushing code to `main` without publishing a Release therefore does **not** trigger an update prompt. Source users can pull the latest code manually with `git pull` (keeping local `data/` untouched), while packaged users download the new archive from Releases and overwrite, keeping their own `data/` folder.
</details>

## Known Limitations

- Read-only tool: no edits, re-runs, or saves of the Aspen model, no closed-loop optimization, and no write-back to Aspen
- Prerequisites: the standard parameter tables for Pipe sizing and Heat-Exchanger L2 are built in (compact numeric tables from GB/T 17395-2024, GB/T 20801.1-2025 and GB/T 28712.2-2023), so no user-supplied CSVs are required; pump $\text{NPSH}_a$ needs `PBUB` output (or manual $p_v$); component mass flows in balance reports need all stream compositions read
- Piping limits: max **DN1000**; vacuum external-pressure buckling is an **elastic pre-screen only** (not a formal drawing check; use GB/T 150.3 charts above 300 °C); line friction covers only the suction/discharge circuits of the pump (**no plant-wide hydraulic balance**); GB 50235 pressure testing covers above-ground steel / nonferrous piping only (**not buried, cast-iron, or jacketed piping**)
- Pumps & measured scope: ledger checks cover model completeness, $\text{NPSH}$, and installed motor power only; $\text{NPSH}_r$ comes from vendor literature entered manually or matched from the bundled Zhonglian Pump public catalog or user-imported vendor curves (piecewise linear interpolation for multi-point curves, no extrapolation outside sample flow ranges; window matching for single-point specs). Verify that Aspen pump differential pressure does not already include external elevation/friction before adding them. COM capture is verified under `MET` / `METCBAR` unit sets, while `ENG` is derived by definition and not yet live-tested
- Heat-exchanger boundaries: L2 shortcut checks cover single-phase sensible heat in shell-and-tube exchangers plus utility steam-condensation estimates (plate/air-cooled units and process-side phase-change zoning are out of scope). Heater utility operating pressure must be entered manually or via a user preset `p_bar`; missing pressure drop or allowable pressure drop yields `unknown` with no recommendation. `pass` never replaces EDR rating, vibration, or mechanical checks
- Offline import boundaries: `.apw` projects must first be run and saved as `.bkp` in Aspen (input-only unrun backups are rejected); `.bkp` offline parsing does not extract per-tray compositions, heat-exchanger L1 property caches, or certain other fields, and standard-condition volumetric flow units are left blank and flagged; CSV / Excel template convergence is user-declared and not verified by Aspen COM
- Windows 10 / 11 only; live COM capture requires an interactive local desktop session with Aspen Plus, whereas offline viewing, offline import, and pure calculations do not require an Aspen session
- Bundled samples and parameter tables are for demonstration, learning, and calculation logic only; they never replace official standards or engineer review

## Release History

**Latest: [v1.13.1](https://github.com/DonkeyHeng/Casebook/releases/tag/v1.13.1)** (Full history and binaries on [Releases](https://github.com/DonkeyHeng/Casebook/releases))

- **v1.13.1**: Fixes cross-case data writes during asynchronous reads and case switches: stream-composition saves, pipe settings, comparisons, and reports are each tied to their owning case, stale requests are discarded on switch, and exit waits for pending saves. Unifies report device selection with a tri-state Select All, corrects compare summaries and zero-overlap messages, adds narrow-window and desktop-shell breakpoint layouts, table scroll hints, and keyboard-focus / ARIA labels for pipes and flowsheets; fixes high-DPI window size growth and off-screen restoration, tightens local export and CSP, and waits for in-flight writes before closing. Splits comparison, section, and pump-line data access through service and store ports with architecture tests, and adds version resources and optional signing to the build script. Verified on Python 3.15: `pytest` 268 passed, `selftest` 2,893 additional harness assertions with database consistency passing, and `check_render` 383 assertions passing.
- **v1.13.0**: Completes pump and heat-exchanger sizing loops—pump sizing adds the bundled public Zhonglian Pump catalog (read-only fallback) and user-imported vendor curves, NPSH margin, design-head hydraulics, and control-valve / equipment pressure-drop inputs, with model / NPSH / installed-motor checks in the ledger; L2 heat-exchanger fixes cover pressure-drop, fouling, and area-margin judgments; equipment-page Word export adds 12-column initial summaries for pumps and heat exchangers (detail drawers keep 15-column schedules), with ledger, Excel, Word, and AI pack data from one source; a new sidebar **"Read pump & heat-exchanger details"** checkbox batch-preloads details with the main read; component Chinese names now come from a Wikidata table (17,661 entries) with curated overrides; the desktop shell uses a page-drawn title bar. Verified on Python 3.15: `pytest` 239 passed, `selftest` 2,677 additional harness assertions with database consistency passing, and `check_render` 354 assertions passing.
- **v1.12.0**: Adds offline case import (post-run `.bkp` vector parsing and layered CSV / ZIP / Excel templates, preview-before-commit with file-hash verification, source badges, and null-preserving gaps), a local stdio MCP Server (14 tools with host confirmation for side effects), and service-layer refactoring of large modules plus HTTP/CLI integration. Fixes snapshot `utilities` persistence, offline exchanger hot/cold side mapping, energy streams, and multistage compressor power fallback. The bundled sample is now a converged snapshot with warnings (121 streams, 2,178 composition rows). Verified on Python 3.15: `pytest` 218 passed, `selftest` 2,353 additional harness assertions with database consistency passing, and `check_render` 317 assertions passing.
- **v1.11.1**: L2 heat-exchanger geometry verdict badges now reveal their rationale on hover / focus—the backend adds `reasons` with severity level, reason code and actual-vs-allowable values (grouped into failed checks, capped conclusions, hints and missing data), and the UI renders them in a tooltip; old caches with only `notes` fall back to plain text. Verified: `pytest` 170, `selftest` 1878, `check_render` 315.

- **v1.11.0**: Pipe and heat-exchanger sizing tables are now **bundled and zero-config**—compact numeric extracts of GB/T 17395-2024 Tables 1 & 4, GB/T 20801.1-2025 Table B.1, and the GB/T 28712.2-2023 exchanger series live under `datasets/` (numbers only, no standard text). Loading is two-tier (built-in → user): imports override matching primary keys without wiping built-ins. Added `data-manifest.md`/`sources.json` provenance and `DISCLAIMER.md`. Verified: `pytest` 170, `selftest` 1868, `check_render` 302.

- **v1.10.1**: Utility-side heat exchange no longer stops at missing data. The reader now keeps `UTILITY_TYPE` and utility inlet/outlet enthalpies; sensible-heat cp is back-calculated from the measured Δh/ΔT, λ/μ/ρ come from a built-in saturated-water table, and isothermal steam uses a Nusselt condensation film coefficient (result capped at reference). Utility duty flow is derived from $|Q|/|\Delta h|$ instead of the header circulation rate; older snapshots without enthalpy keep the previous fallback. Verified: `pytest` 167, `selftest` 1854, `check_render` 302.

- **v1.10.0**: Unified 9 heat-exchanger property-gap codes (block / warn / info) with cached `unit_gaps` and 4-sheet EDR export (`EDR物性`); added GB 50235-2010 §8.6 piping pressure testing, thin-wall yield checks, and `V18–V22`. Verified: `pytest` 166, `selftest` 1837, `check_render` 302.
- **v1.9.1**: Fixed vacuum design external pressure at 1.0 bar aligned with `-0.1` model codes; unified manual versioning and documentation.
- **v1.9.0**: Completed piping strength basis—welded pipe $\varphi=0.85$ & GB/T 709 tolerance, temperature-interpolated vacuum modulus (`V16`), liquid static head, manual design pressure, and weld inspection check (`V17`).

## Contributing

Issues and Pull Requests are welcome. Before contributing, read [`.github/CONTRIBUTING.md`](.github/CONTRIBUTING.md) and [`docs/conventions.md`](docs/conventions.md); after changes, keep all gates green (`ruff check .`, `ruff format --check .`, `pytest`, `python -m tools.selftest`, `node tools/check_render.mjs`, plus `tools.check_public_safe`), and **never commit `.apw`/`.bkp` models, copyrighted standards, or `data/`**. Report vulnerabilities privately via [`.github/SECURITY.md`](.github/SECURITY.md).

- **Contact**: QQ `2655972249` / WeChat `User_DonkeyHeng` (GitHub Issues preferred)

## License

This project is licensed under the [Apache License 2.0](LICENSE): free to use, modify, and redistribute, provided that the copyright and license notices are retained (full text in [`LICENSE`](LICENSE)).

## Acknowledgements

- The molar-flow self-check criterion (v1.7.1) was inspired by [kingsAir/cad-pfd-drafting](https://github.com/kingsAir/cad-pfd-drafting) (criterion only, no code copied). Thanks also to everyone sharing Aspen automation and node-path insights.
- Aspen Plus and related names are trademarks of Aspen Technology, Inc.; this project is not affiliated with the company and contains none of its software.

## Cost

- The tool is free under the Apache License 2.0; there is no cloud service and no usage fee
- **Live capture from Aspen Plus** requires your own **Aspen Plus license** and a locally completed model run; viewing saved cases, importing CSV / Excel templates, or loading the bundled sample does not launch Aspen (an offline `.bkp` itself must first be run and saved from Aspen)
