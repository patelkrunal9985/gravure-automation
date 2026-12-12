# KREATIV GRAVURE — END-TO-END PREPRESS AUTOMATION ARCHITECTURE
Version 2.0  |  2026-07-28  (updated with confirmed decisions)

This document is the single source of truth for the automation. Nothing is built until
the plan is reviewed and approved section by section.

──────────────────────────────────────────────────────────────────────────────
0. HIGH-LEVEL FLOW (what the operator sees on Dashboard v3)
──────────────────────────────────────────────────────────────────────────────

[Dashboard v3] ──► [Intake Screen] ──► [NAS Ready] ──► [Prepress Pipeline]
      │                  │                │                  │
      │                  ▼                ▼                  ▼
      │            Enter SO #        Create folders       Auto / Manual stages
      │                  │                │                  │
      ▼                  ▼                ▼                  ▼
   Role menu       Fetch from ERP     XML + metadata     Artpro → PS → Approval
   Queue           Build XML          Save to NAS/       → Step&Repeat →
   Audit Log       Verify data        XML/              Engraving → Ship

Every stage is a **tile on Dashboard v3**. Manual stages show a "Work" button.
Auto stages show progress. The Audit Log is global.
**Each stage has both Manual and Auto mode** — operator chooses per job.

──────────────────────────────────────────────────────────────────────────────
1. NAS FOLDER PROTOCOL (non-negotiable)
──────────────────────────────────────────────────────────────────────────────

Root (development: `C:\Users\patel\Desktop\GravureJobs\` — replaces NAS UNC for local dev)

    YYYY\                          ← 4 digits after KG (e.g. 2627)
        MMMM\                      ← full English month name (July, August)
            Customer Name\         ← exactly `customer_name` from Sales Order, sanitised
                SO_NUMBER\         ← full SO (KG2627070268)
                    Artpro Approved\     ← final artpro+ PDFs that passed QC
                    Kreativ Files\       ← working files (converted PDFs, PSDs)
                    Customer Files\      ← originals dropped by artist
                    XML\                 ← job ticket + per-cylinder XML

Rules
• Create **only if missing** — `os.makedirs(exist_ok=True)`
• Sanitise each path component: remove `\ / : * ? " < > |`, collapse spaces
• If customer name changes in ERP, **do not rename** — folder name is immutable
  once created; new SO gets new folder
• Every folder creation / access is logged to Audit Log with timestamp + operator

──────────────────────────────────────────────────────────────────────────────
2. DASHBOARD v3 — INTAKE SCREEN (new view)
──────────────────────────────────────────────────────────────────────────────

Route: `#intake` (sidebar entry under "Intake" group, visible to `intake` +
`supervisor` roles)

UI
┌──────────────────────────────────────────────────────────────────────┐
│  INTAKE — Create Job from Sales Order                                │
├──────────────────────────────────────────────────────────────────────┤
│  Sales Order #  [ KG2627070283        ]  [ FETCH & VERIFY ]          │
│                                                                        │
│  ──────────────────  VERIFICATION RESULT  ─────────────────────────  │
│  ✅ Required ERP fields      : 24 / 24 present                       │
│  ✅ Colour rows              : 2  (declared 2)                       │
│  ⚠️ Colour classification    : SP, SP BG → UNKNOWN (no rule)         │
│  ⛔ Unresolved ticket values : 21  (6 MACHINE, 10 POLICY, 5 UNKNOWN) │
│                                                                        │
│  [ SHOW DETAILS ]   [ OVERRIDE & CREATE ]   [ CANCEL ]              │
└──────────────────────────────────────────────────────────────────────┘

Behaviour
1. Operator enters SO → clicks **FETCH & VERIFY**
2. Backend calls `verify_sales_order.py` (strict mode)
3. Result panel shows **exact** breakdown (green / amber / red)
4. **OVERRIDE & CREATE** only enabled when **ERP data is complete**
   (missing ERP fields = hard block; unresolved ticket values = soft block
   with explicit "I accept unknowns" checkbox)
5. On create:
   a. NAS folders created (idempotent)
   b. `*_master.xml`, `*_CYL*.xml`, `*_erp_source.json` written to `XML/`
   c. `_job_state.json` created with stage = `INTAKE`, status = `CREATED`
   d. Audit Log entry: `INTAKE_CREATED {so, operator, timestamp, nas_path}`
   e. Dashboard job tile appears in **Intake** group, role = `intake`

──────────────────────────────────────────────────────────────────────────────
3. LOCAL AGENT — THE WEB↔NAS BRIDGE (single point of truth)
──────────────────────────────────────────────────────────────────────────────

Problem: ERP (krunal.kreativgravures.com) is cloud; NAS + AE + Collage +
Navigator are on-prem. The browser cannot touch NAS or launch AE.

Solution: **`gravure-agent`** — a lightweight Python service running on the
on-prem Windows machine that has NAS access and AE/Collage/Navigator installed.

┌──────────────┐      HTTPS (mutual TLS)      ┌──────────────────┐
│ Dashboard v3 │ ◄──────────────────────────► │  gravure-agent   │
│  (browser)   │   REST + WebSocket (events)  │  (on-prem, NAS)  │
└──────────────┘                               └────────┬─────────┘
                                                        │
                            ┌───────────────────────────┼───────────────────┐
                            ▼                           ▼                   ▼
                       NAS folders                 AE / Artpro+         Collage /
                       (read/write)                Navigator            engraving
                            │                           │                   │
                            └───────────────────────────┴───────────────────┘
                                          Shared NAS = source of truth

Agent responsibilities (only these)
• `POST /intake/fetch`        → call ERP, run verify, return result
• `POST /intake/create`       → create NAS folders, write XML, emit event
• `POST /files/open-folder`   → return `file://` URI or launch Explorer
• `POST /files/convert`       → CDR/AI/AP/PSD → PDF (Artpro+ compatible) via COM
• `POST /prepress/run`        → launch Artpro+ script, return job_id
• `POST /prepress/status`     → poll Artpro+ / Navigator queue
• `GET  /engraving/params`    → read assigned params (from Collage/ERP)
• `POST /engraving/assign`    → write assigned params back to ERP
• `POST /engraving/start`     → push package to Navigator watched folder
• `WS   /events`              → push stage changes to Dashboard in real-time

Auth: mTLS with self-signed CA (generated once, pinned). Dashboard holds client
cert. No passwords in browser. Agent reads `FRAPPE_*` from local `.env`.

Deployment: single Windows exe (PyInstaller) or `python -m gravure_agent`.
Runs as a service (NSSM) on a **dedicated on-prem Windows 10/11 box** with:
- NAS access (domain account with read/write on share) — **dev: local desktop folders**
- Artpro+ COM licence
- CorelDRAW COM licence
- Illustrator COM licence
- Photoshop COM licence
- Navigator watched folder access
- Ghostscript installed

Logs to `C:\GravureAgent\logs\`.

──────────────────────────────────────────────────────────────────────────────
4. ARTIST WORKFLOW — CUSTOMER FILES → KREATIV FILES
──────────────────────────────────────────────────────────────────────────────

Stage: `WAIT_ART` (manual, role `prepress` or `artwork`)

Dashboard tile shows:
• SO tile in `WAIT_ART` with **OPEN CUSTOMER FILES** button
• Click → agent returns `file:///C:/Users/patel/Desktop/GravureJobs/.../Customer Files` → Explorer opens
• Artist drops originals (CDR, AI, AP, PDF, PSD, TIFF, EPS)
• Dashboard shows file list with status: `ORIGINAL` / `CONVERTING` / `READY` / `FAILED`

Conversion (agent endpoint `POST /files/convert`)
Input: `{ "so": "KG2627070283", "files": ["design.cdr", "logo.ai"] }`

For each file:
1. Detect extension → dispatch:
   • `.cdr`  → CorelDRAW COM `PublishToPDF` (preserve layers, CMYK, overprints)
   • `.ai`   → Illustrator COM `SaveAs PDF` (PDF/X-4, preserve artboards, layers)
   • `.ap`   → Artpro+ `ExportPDF` (native)
   • `.psd`  → Photoshop COM `SaveAs PDF` (layers → pages, maintain transparency)
   • `.eps`  → Ghostscript `ps2pdf` (high-res)
   • `.pdf`  → verify PDF/X-4 compliant, else re-distill via Ghostscript
   • others  → reject with reason
2. Output → `Kreativ Files\<original_stem>.pdf`
3. Log conversion (agent + Audit Log): `CONVERTED {file, tool, duration, ok}`
4. Dashboard updates tile: `READY` + preview thumb

Rule: **Original never modified.** Converted PDF is the working artefact.

──────────────────────────────────────────────────────────────────────────────
5. PREPRESS PIPELINE — COMPLETE ARTPRO+ STAGE CATALOGUE
──────────────────────────────────────────────────────────────────────────────

All stages below can run in **Auto** (background, progress %) or **Manual**
(operator clicks **RUN** / **NEXT** on the tile). Default per stage is configurable.

Stage group: `prepress`  |  Roles: `prepress` (work), `supervisor` (see all)

| Stage Key | Artpro+ Action | Input | Output (to Kreativ Files) | Default Mode |
|---|---|---|---|---|
| `ARTPRO_IMPORT` | Import PDF, validate geometry vs XML | PDF from `WAIT_ART` | `*_imported.ap` | Auto |
| `ARTPRO_TRAP` | Auto-trap (width from `shopPolicy.trapWidthMM`) | `*_imported.ap` | `*_trapped.ap` | Auto |
| `ARTPRO_SEP` | Separation by ink (process + spot + white + varnish) | `*_trapped.ap` | `*_SEP_<ink>.ap` per colour | Auto |
| `ARTPRO_BLEED` | Add bleed (config: 3 mm default) | separations | `*_BLEED_<ink>.ap` | Auto |
| `ARTPRO_ENHANCE` | Image enhancement (sharpen, density, profile, descreen) | `*_BLEED_<ink>.ap` | `*_ENH_<ink>.ap` | Auto |
| `ARTPRO_COLOUR_MGMT` | Apply ICC profiles, ink limiting, GCR/UCR | enhanced seps | `*_CM_<ink>.ap` | Manual |
| `ARTPRO_LAYOUT` | Step & repeat per `LanesAcross` × `RepeatsAround` | CM seps | `*_LAYOUT_<ink>.ap` | Auto |
| `ARTPRO_REG` | Add registration marks (cross + bullseye, ISO 12647) | layout | `*_REG_<ink>.ap` | Auto |
| `ARTPRO_TRACKER` | Add tracker lines (config: spacing, weight) | `*_REG_<ink>.ap` | `*_TRK_<ink>.ap` | Auto |
| `ARTPRO_EYEMARK` | Add eye mark (position from `shopPolicy.eyeMarkPosition`) | `*_TRK_<ink>.ap` | `*_EM_<ink>.ap` | Auto |
| `ARTPRO_SLIT` | Add slitting marks (type, offset, weight) | `*_EM_<ink>.ap` | `*_SLIT_<ink>.ap` | Auto |
| `ARTPRO_BARCODE` | Add job barcode (SO + cylinder) | `*_SLIT_<ink>.ap` | `*_BC_<ink>.ap` | Manual |
| `ARTPRO_FINAL` | Merge → single Artpro+ PDF per cylinder (all inks + marks) | `*_BC_<ink>.ap` | `KG2627070283_CYL1_SP_artpro.pdf` | Auto |

**Each stage:**
• Launched via agent `POST /prepress/run {stage, so, mode: "auto|manual"}`
• Artpro+ script reads `XML/<SO>_master.xml` for geometry, ruling, colours
• Progress pushed via WebSocket → Dashboard progress bar (auto) or spinner (manual)
• On complete: file written, `_job_state.json` stage advanced, Audit Log
• **Manual gate** after `ARTPRO_FINAL`: **QC_COMPARE** (role `qc`)
  - Dashboard shows side-by-side: original PDF vs final Artpro PDF
  - Operator: **APPROVE** → stage = `CLIENT_APPROVAL` or **REJECT** → back to `ARTPRO_TRAP` with note

──────────────────────────────────────────────────────────────────────────────
6. PHOTOSHOP CORRECTION (manual stage — no automation yet)
──────────────────────────────────────────────────────────────────────────────

Stage: `PHOTOSHOP` (manual, role `prepress`)

• Dashboard button: **OPEN IN PHOTOSHOP** → agent launches PS with the
  `Kreativ Files\*_artpro.pdf` (PS can open PDF as layered)
• Operator makes corrections (density, moiré, text, damage) — **fully manual**
• Save → `Kreativ Files\*_PS_corrected.pdf`
• Dashboard: **SUBMIT CORRECTION** → advances to `CLIENT_APPROVAL`
• Audit Log: `PHOTOSHOP_CORRECTION {so, operator, timestamp, notes}`

*Future: scripted actions (auto-level, moiré removal, text sharpening) can be added later.*

──────────────────────────────────────────────────────────────────────────────
7. CUSTOMER APPROVAL LOOP (manual for now)
──────────────────────────────────────────────────────────────────────────────

Stage: `CLIENT_APPROVAL` (manual, role `cs` / `supervisor`)

• Dashboard: **RENDER JPG** → agent renders JPG/PNG from corrected PDF
  (Ghostscript `gs -sDEVICE=png16m -r150`) → saves to `Customer Files\approval_<ts>.jpg`
• **Manual send**: Operator emails / WhatsApp / calls customer with the JPG
• Customer responds verbally / email → Operator clicks **APPROVED** or **CHANGES REQUESTED** on Dashboard
• **APPROVED** → auto advance to `ARTPRO_FINAL_RECHECK` (quick QC)
• **CHANGES REQUESTED** → back to `PHOTOSHOP` with customer note (free text)
• Audit Log: `CLIENT_APPROVAL {so, operator, timestamp, decision, note}`

*Future: automated email/WhatsApp portal with callback links.*

──────────────────────────────────────────────────────────────────────────────
8. NAVIGATOR + COLLAGE — ENGRAVING HANDOFF
──────────────────────────────────────────────────────────────────────────────

Navigator (Heidelberg) = job queue manager. Collage = engraving cell
preparation. AE = Artpro Engine (RIP).

**Integration: Watched Folder** (simpler, no API dependency)
- Agent writes package to `C:\Users\patel\Desktop\NavigatorIn\<SO>\`
- Navigator watches this folder, picks up jobs automatically

Package contents per SO:
```
NavigatorIn\KG2627070283\
  KG2627070283_master.xml          ← job ticket
  KG2627070283_CYL1_SP_artpro.pdf  ← final PDF per cylinder
  KG2627070283_CYL2_SPBG_artpro.pdf
  engraving_params.json            ← assigned params (see below)
```

**Engraving params flow (NEW — not in ERP today):**
1. Engraving operator opens job in Collage UI
2. For each cylinder: selects/enters **stylus, angle, shadow, highlight, channel, machine**
3. Operator clicks **SAVE PARAMS** in Collage (or external tool) → writes `engraving_params.json`
4. Agent `POST /engraving/assign` reads this JSON → **writes back to ERP**
   - Creates/updates `Engraving Details` child table rows on the Sales Order
   - Fields: `date`, `color`, `stylus`, `angel`, `shadow`, `highlight`, `channel`, `machine`, `remarks`
5. Navigator → Collage → AE rips with these params → Collage prepares cells
6. Engraving operator starts engraving
7. Navigator status events → Agent → Dashboard WebSocket → tile updates

**Machine mapping (4 machines):**
- Ohio GT #1 → `machine: "OHIO_GT_1"`
- Ohio GT #2 → `machine: "OHIO_GT_2"`
- 2215 HS #1 → `machine: "HS_2215_1"`
- 2215 HS #2 → `machine: "HS_2215_2"`

──────────────────────────────────────────────────────────────────────────────
9. DASHBOARD v3 — STAGE MAP (updated with Manual/Auto per stage)
──────────────────────────────────────────────────────────────────────────────

GROUPS (sidebar, top-to-bottom):
1. `intake`        → INTAKE (new screen)
2. `artwork`       → WAIT_ART  (manual: open folder, convert, **MARK READY**)
3. `prepress`      → ARTPRO_IMPORT, ARTPRO_TRAP, ARTPRO_SEP, ARTPRO_BLEED,
                      ARTPRO_ENHANCE, ARTPRO_COLOUR_MGMT, ARTPRO_LAYOUT,
                      ARTPRO_REG, ARTPRO_TRACKER, ARTPRO_EYEMARK, ARTPRO_SLIT,
                      ARTPRO_BARCODE, ARTPRO_FINAL
                      (each: Auto default, Manual override), QC_COMPARE (manual)
4. `correction`    → PHOTOSHOP (manual)
5. `approval`      → CLIENT_APPROVAL (manual), ARTPRO_FINAL_RECHECK (auto)
6. `output`        → NAV_SUBMIT (manual: **PUSH TO NAVIGATOR**), ENGRAVING_MONITOR
                      (auto: polls Navigator status via agent)
7. `engraving`     → ENGRAVING_PARAMS (manual: assign in Collage → **SAVE TO ERP**),
                      ENGRAVING_DONE (manual: operator confirms), SHIP (manual)

Each group = one sidebar entry. Each stage = one tile in the stage monitor
for that group. Role gating unchanged.

**Tile controls per stage:**
- Auto mode: shows progress bar, **FORCE ADVANCE** button (supervisor only)
- Manual mode: shows **RUN** / **NEXT** / **COMPLETE** buttons
- All modes: **HOLD** (with reason), **REWORK** (back to previous with note)

──────────────────────────────────────────────────────────────────────────────
10. STATE & AUDIT — SINGLE SOURCE OF TRUTH
──────────────────────────────────────────────────────────────────────────────

`_job_state.json` (in SO folder on desktop)
```json
{
  "so": "KG2627070283",
  "stage": "ARTPRO_TRAP",
  "status": "RUNNING",          // CREATED | RUNNING | DONE | BLOCKED | HOLD | REWORK
  "mode": "auto",               // "auto" | "manual"
  "progress": 42,               // 0–100 for auto stages
  "updated": "2026-07-28T14:35:12Z",
  "operator": "prepress@kreativ",
  "nas_root": "C:\\Users\\patel\\Desktop\\GravureJobs\\2627\\July\\PRINTEN ENTERPRISE\\KG2627070283",
  "history": [
    {"stage":"INTAKE","status":"DONE","mode":"manual","at":"...","by":"..."},
    {"stage":"WAIT_ART","status":"DONE","mode":"manual","at":"...","by":"..."}
  ],
  "engraving_params_assigned": false
}
```

Audit Log (global, append-only, also pushed to ERP `Graphics Activity` when
write permission granted):
```
2026-07-28T14:30:00Z  INTAKE_CREATED         KG2627070283  intake@kreativ
2026-07-28T14:31:12Z  FOLDER_OPENED          KG2627070283  prepress@kreativ  Customer Files
2026-07-28T14:32:05Z  FILE_CONVERTED         KG2627070283  agent               design.cdr → PDF 1.2s OK
2026-07-28T14:35:00Z  STAGE_STARTED          KG2627070283  agent               ARTPRO_TRAP (auto)
2026-07-28T14:35:42Z  STAGE_COMPLETED        KG2627070283  agent               ARTPRO_TRAP → _trapped.ap
2026-07-28T15:10:00Z  STAGE_MANUAL_RUN       KG2627070283  prepress@kreativ  ARTPRO_COLOUR_MGMT
2026-07-28T15:45:00Z  QC_COMPARE_REJECT      KG2627070283  qc@kreativ          "trapping too heavy" → REWORK ARTPRO_TRAP
2026-07-28T16:00:00Z  CLIENT_APPROVAL        KG2627070283  cs@kreativ          APPROVED
2026-07-28T16:30:00Z  NAV_PACKAGE_WRITTEN    KG2627070283  agent               NavigatorIn\KG2627070283\
2026-07-28T17:00:00Z  ENGRAVING_PARAMS_SAVED KG2627070283  engraving@kreativ   written to ERP
```

──────────────────────────────────────────────────────────────────────────────
11. CONFIGURATION (single file, not in repo)
──────────────────────────────────────────────────────────────────────────────

`config.yaml` (on agent machine):
```yaml
nas_root: "C:\\Users\\patel\\Desktop\\GravureJobs"      # DEV: local desktop
erp:
  site: "https://krunal.kreativgravures.com"
  api_key: "***"
  api_secret: "***"
agent:
  bind: "0.0.0.0:8443"
  cert_dir: "C:\\GravureAgent\\certs"
artpro:
  com_prog_id: "Artpro.Application"
  script_dir: "C:\\GravureAgent\\scripts\\artpro"
photoshop:
  com_prog_id: "Photoshop.Application"
coreldraw:
  com_prog_id: "CorelDRAW.Application"
illustrator:
  com_prog_id: "Illustrator.Application"
navigator:
  mode: "watched_folder"
  watch_folder: "C:\\Users\\patel\\Desktop\\NavigatorIn"   # DEV: local desktop
  poll_interval_sec: 10
conversion:
  ghostscript: "C:\\Program Files\\gs\\gs10.04.0\\bin\\gswin64c.exe"
  png_dpi: 150
machines:
  - id: "OHIO_GT_1"
    name: "Ohio GT #1"
  - id: "OHIO_GT_2"
    name: "Ohio GT #2"
  - id: "HS_2215_1"
    name: "2215 HS #1"
  - id: "HS_2215_2"
    name: "2215 HS #2"
audit:
  also_write_to_erp: false
```

`rules.json` (already exists, extended with `machine` + `shopPolicy` sections
with `verified: false` — see earlier work).

──────────────────────────────────────────────────────────────────────────────
12. REWORK FLOW (customer rejection)
──────────────────────────────────────────────────────────────────────────────

If customer rejects at `CLIENT_APPROVAL`:
1. Operator clicks **CHANGES REQUESTED** + enters note
2. Stage → `PHOTOSHOP` with `rework_reason: "customer: <note>"`
3. **Entirely manual from here** — team works in Artpro+/PS/Corel as needed
4. When ready, operator clicks **RESUBMIT FOR APPROVAL** → back to `CLIENT_APPROVAL`
5. No automated loop — human judgment until customer approves.

──────────────────────────────────────────────────────────────────────────────
13. PARALLEL CYLINDER PROCESSING (4 machines)
──────────────────────────────────────────────────────────────────────────────

- One SO = one job ticket, but cylinders can be assigned to different machines
- `engraving_params.json` specifies `machine` per cylinder
- Navigator queues per machine; Collage prepares cells per machine
- Dashboard `ENGRAVING_MONITOR` shows 4 columns (one per machine) with cylinder status
- `SHIP` stage only advances when **all cylinders** report `ENGRAVING_DONE`

──────────────────────────────────────────────────────────────────────────────
14. IMPLEMENTATION ORDER (updated)
──────────────────────────────────────────────────────────────────────────────

Phase 0 — Foundation (1–2 weeks)
• Finalise `config.yaml` (local desktop paths confirmed above)
• Generate self-signed CA + agent/client certs
• Build `gravure-agent` skeleton:
  - mTLS server (aiohttp + ssl)
  - Local desktop idempotent mkdir (SO → YYYY\MMMM\Customer\SO\{4 folders})
  - ERP fetch/verify (reuse `verify_sales_order.py`)
  - XML write to `XML/` + `_job_state.json` + Audit Log append
• Dashboard v3 Intake screen (fetch → verify → create)
• End-to-end test: SO → Desktop folders + XML + `_job_state.json` + Audit Log

Phase 1 — Artist → Prepress (1–2 weeks)
• `WAIT_ART` tile: **OPEN FOLDER** (file://), file list, **CONVERT** button
• COM conversion: CDR/AI/AP/PSD/EPS/PDF → PDF (Artpro+ compatible)
• Dashboard file status badges, preview thumbs
• `_job_state.json` stage transitions, WebSocket events

Phase 2 — Automated Prepress (3–4 weeks)
• Artpro+ script harness (one `.py` script per stage, driven by XML)
  - COM automation via `pywin32` / `comtypes`
  - Each script: `main(xml_path, input_ap, output_ap, params_dict)`
• Agent `prepress/run` + progress polling (stdout parsing → WebSocket)
• Dashboard auto-stage progress bars, Manual/Auto toggle per stage
• `QC_COMPARE` side-by-side viewer (PDF.js or embedded)

Phase 3 — Photoshop + Approval (1–2 weeks)
• `PHOTOSHOP` tile: **OPEN IN PS** (COM launch), **SUBMIT CORRECTION**
• `CLIENT_APPROVAL`: **RENDER JPG** (Ghostscript), **APPROVE / CHANGES**
• Rework flow: reject → `PHOTOSHOP` with note

Phase 4 — Navigator + Engraving (2–3 weeks)
• Watched folder package writer (`NavigatorIn\<SO>\`)
• `engraving_params.json` schema + Collage integration notes
• `POST /engraving/assign` → writes to ERP `Engraving Details` child table
• `NAV_SUBMIT` tile: **PUSH TO NAVIGATOR**
• `ENGRAVING_MONITOR`: 4-machine columns, polls Navigator status
• `ENGRAVING_PARAMS` tile: **SAVE TO ERP** (reads Collage/JSON → ERP)
• `SHIP` stage: all cylinders done → complete

Phase 5 — Hardening (ongoing)
• Retry / resume for auto stages
• Role-based Audit Log filters
• ERP write-back for `Graphics Activity` (when permission granted)
• Parallel cylinder assignment UI

──────────────────────────────────────────────────────────────────────────────
15. WHAT I NEED FROM YOU TO START PHASE 0
──────────────────────────────────────────────────────────────────────────────

1. **Confirm local desktop paths** — `C:\Users\patel\Desktop\GravureJobs` and `C:\Users\patel\Desktop\NavigatorIn` (or tell me different)
2. **Confirm agent machine specs** — your current Windows machine has:
   - Artpro+ COM licence
   - CorelDRAW COM licence
   - Illustrator COM licence
   - Photoshop COM licence
   - Ghostscript installed (or tell me path)
3. **Machine IDs confirmed** — Ohio GT 1/2, 2215 HS 1/2 (as above)

That's it. With these 3 items I can start Phase 0 code.