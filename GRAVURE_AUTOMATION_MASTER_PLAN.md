# GRAVURE PRE-PRESS AUTOMATION — MASTER PLAN v2.0
### Production-Safe · Gated Rollout · Per-Job Dashboard
**Esko Automation Engine + ArtPro+ + Photoshop + Ohio GT / Daetwyler Gravostar 2215 HS / Navigator 10 / Colage**

---

## 📋 DOCUMENT CONTROL

| Field | Value |
|-------|-------|
| **Project** | Kreativ Gravures — Gravure Pre-Press Automation |
| **Version** | **2.0 (Production-Safe / Gated / Dashboard)** |
| **Date** | 2026-12-11 |
| **Supersedes** | v1.0 and the earlier `IMPLEMENTATION_PLAN.md` (both removed) |
| **Status** | Ready for execution — **does not touch production until Gate G9** |

### What changed vs v1.0
1. **Build in isolation** — everything is built in a DEV environment first; production is read-only until cutover.
2. **Gate-controlled phases** — no phase advances without a signed Go/No-Go gate, and every phase has a rollback.
3. **Feature flags + kill switch** — any automated node can be turned OFF instantly.
4. **Per-job dashboard from Day 1** — every job writes a state file; a dashboard shows stage, decisions, parameters, artifacts.
5. **Shadow mode** — the full pipeline runs on real jobs *in parallel* with the manual process, producing outputs to a dev folder only, so quality is proven before any cutover.
6. **Spine-first order** — XML contract + AE intake skeleton come first (not last), so integration is proven from week 1.

---

## 🚨 SECTION 1 — PRODUCTION SAFETY CONTRACT (NON-NEGOTIABLE)

These rules apply to every phase. If a step would violate one, STOP.

| # | Rule | Why |
|---|------|-----|
| S1 | **No writes to production folders** until Gate G9 (cutover). All writes go to `D:\Gravure_Automation_DEV\`. | Protects live jobs |
| S2 | **No edits to existing AE workflows** — only create new, namespaced workflows (`DEV_`, `SHADOW_`), left **disabled** until used. | Existing flow stays intact |
| S3 | **No edits to existing ArtPro+ Action Lists, droplets, ICC profiles, or SmartMarks** — create new files with new names only. | No regression in current scripts |
| S4 | **No drops into production Navigator/Colage/engraver hot folders** except in a scheduled test window AND to a test RIP config (see S5). | Prevents phantom jobs on the engraver |
| S5 | **Navigator/Colage testing** — use a dedicated TEST hot folder or a maintenance window with the operator present. Never drop test PDFs during production runs. | No machine disruption |
| S6 | **Read-only to production data** — job cards, artwork, archive, RIP output are *read* (copied), never modified in place. | No data loss |
| S7 | **Backup before any production change** — export the affected AE workflow / Action List / config and store timestamped copy in `_backup\`. | Guaranteed restore |
| S8 | **Every change is additive & reversible** — new folder, new workflow, new file. Revert = disable/remove the new item. Nothing existing is altered. | Instant fallback |
| S9 | **Kill switch exists at all times** — `KILL_SWITCH=true` disables all DEV/SHADOW automation instantly. Production manual flow is unaffected because it was never touched. | Emergency stop |
| S10 | **Change window + notice** — any phase that touches production-adjacent systems is done in an agreed window with the shift supervisor informed. | Coordination |
| S11 | **One phase at a time** — never build two phases simultaneously. Finish → test → gate → next. | Traceable |
| S12 | **No credentials in files or chat** — use service accounts / API keys stored securely. | Security |

---

## 🏗️ SECTION 2 — ENVIRONMENT TOPOLOGY (THREE LANES)

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  LANE 1: PRODUCTION (LIVE)  — runs today, untouched until G9                  │
│  D:\Gravure_Automation\   • existing AE workflows • existing Action Lists      │
│  • existing Navigator/Colage/engraver hot folders                             │
└──────────────────────────────────────────────────────────────────────────────┘
                    ▲ read-only copy of job cards / artwork / archive
                    │
┌──────────────────────────────────────────────────────────────────────────────┐
│  LANE 2: DEV (SANDBOX) — all building happens here                            │
│  D:\Gravure_Automation_DEV\  • DEV_ workflows (disabled by default)           │
│  • new Action Lists • new droplets • new XMLs • fake RIP output folder        │
│  • no connection to engraver                                                  │
└──────────────────────────────────────────────────────────────────────────────┘
                    ▲ copy real jobs (read-only) to prove quality
                    │
┌──────────────────────────────────────────────────────────────────────────────┐
│  LANE 3: SHADOW (PARALLEL RUN) — real data, zero prod writes                  │
│  Runs the DEV pipeline on real job cards alongside the manual process.        │
│  Output goes to DEV folders. NEVER submits to RIP/engraver.                   │
│  Compares automated output vs manual output → trust evidence.                 │
└──────────────────────────────────────────────────────────────────────────────┘
```

**Promotion ladder:** `DEV → SHADOW → LIVE` — each step only via a gate.

---

## 🚦 SECTION 3 — GATE MODEL (CONTROL & FALLBACK)

Every phase ends at a **gate**. A gate = checklist + evidence + sign-off + rollback path.

| Gate | After Phase | Question | If PASS | If FAIL (fallback) |
|------|-------------|----------|---------|--------------------|
| **G0** | P0 Safety & Baseline | Environment isolated, backups made, kill switch tested? | Proceed | Fix isolation; do NOT build |
| **G1** | P1 Spine + Job State | Stub XML creates an AE job & writes state, with production untouched? | Proceed | Disable DEV workflow; delete DEV folder |
| **G2** | P2 Parser | Real card → valid XML → correct cylinders/params, no prod writes? | Proceed | Disable parser call; keep reading manually |
| **G3** | P3 ArtPro+ | Traps/choke/eye-marks correct at 400%, new lists only? | Proceed | Disable ArtPro+ step; old lists untouched |
| **G4** | P4 Photoshop | Droplet output matches pressman acceptance, separate droplet? | Proceed | Disable PS step; manual image prep continues |
| **G5** | P5 Workflow 2 + Navigator | Valid TIFFs + job ticket accepted by TEST RIP only? | Proceed | Disable Navigator submit; no engraver contact |
| **G6** | P6 Proof/Approval | Proof + S&A loop works on test jobs? | Proceed | Disable S&A; manual proof continues |
| **G7** | P7 Repeat | Repeat path pulls archive & matches master? | Proceed | Disable repeat branch; treat as NEW |
| **G8** | P8 Dashboard + P9 Shadow | Shadow run on ≥20 real jobs matches manual, dashboard shows all stages? | Proceed to cutover | Stay in shadow; tune |
| **G9** | P10 Cutover | One job family live, monitored, rollback rehearsed? | Go live per family | Revert family via feature flag |

**Gate register (fill at each gate):**

| Gate | Date | Evidence | Signed by | Result | Rollback performed? |
|------|------|----------|-----------|--------|---------------------|
| G0 |  |  |  | ☐ Pass ☐ Fail | |
| G1 |  |  |  | ☐ Pass ☐ Fail | |
| … |  |  |  | ☐ Pass ☐ Fail | |

---

## 🪧 SECTION 4 — FEATURE FLAGS & KILL SWITCH

Single control file: `D:\Gravure_Automation_DEV\automation_flags.json`

```json
{
  "MODE": "DEV",                     // DEV | SHADOW | LIVE
  "KILL_SWITCH": true,               // true = all automation inert
  "FEATURES": {
    "intake":            false,
    "parser":            false,
    "photoshop":         false,
    "artpro_cleanup":    false,
    "artpro_inkmap":     false,
    "artpro_trap":       false,
    "artpro_eyemark":    false,
    "workflow2_split":   false,
    "mirror":            false,
    "step_repeat":       false,
    "export_separations":false,
    "navigator_submit":  false,
    "proof":             false,
    "repeat":            false
  },
  "LIVE_ALLOWLIST": [],              // job families allowed in LIVE (empty until G9)
  "DASHBOARD": { "enabled": true, "refreshSeconds": 15 }
}
```

**Rules:**
- Every AE task checks its `FEATURES.<flag>`; if `false` → skip / route to manual.
- `KILL_SWITCH=true` → entire pipeline stops; jobs remain in manual flow.
- `navigator_submit` is the **last** flag ever enabled and only in a test window first.
- `LIVE_ALLOWLIST` lists the exact job families cut over (e.g., `["4C_BOPP_PACKAGING"]`).

---

## 🧭 SECTION 5 — CANONICAL JOB STAGES (DASHBOARD BACKBONE)

A job moves through these stages (used by the dashboard):

```
INTAKE → PARSE → JOB_CREATED → WAIT_ART → PREFLIGHT → PHOTOSHOP
→ ARTPRO_CLEANUP → ARTPRO_INKMAP → ARTPRO_TRAP → ART_EYEMARK
→ QC_COMPARE → PROOF_READY → CLIENT_APPROVAL → APPROVED
→ ARCHIVE_MASTER → SPLIT_PLATES → MIRROR → STEP_REPEAT
→ NAV_PREFLIGHT → EXPORT_SEPS → NAV_SUBMIT → RIP_QUEUED
→ ENGRAVING → MEASURE_QC → DONE
                         └──────────────→ EXCEPTION (any stage can route here)
```

Each transition writes to the job's state file (Section 7).

---

## 📦 SECTION 6 — PHASE-BY-PHASE PLAN (ONE AT A TIME)

> Each phase: **Goal → Prod-Impact Check → Build → Exit Test → Gate → Rollback**.

---

### PHASE 0 — SAFETY SETUP & BASELINE (Days 1–2)

**Goal:** Create an isolated DEV lane, back up production, install the kill switch. Nothing built yet.

**Prod-Impact Check (must all be “NO”):**
| Check | Answer must be |
|-------|----------------|
| Create any production folder? | No |
| Modify existing AE workflow? | No |
| Modify existing Action List / droplet? | No |
| Drop into production RIP folder? | No |

**Build steps:**
1. Create DEV tree `D:\Gravure_Automation_DEV\` mirroring production names (see Appendix F).
2. Create `_backup\<date>\` and export copies of all existing AE workflows, Action Lists, droplets, ICC profiles, SmartMarks.
3. Confirm DEV AE workflows are **disabled/absent** (none created yet).
4. Create `automation_flags.json` with `KILL_SWITCH=true`, all features `false`, `MODE=DEV`.
5. Create a **test RIP folder** `D:\Gravure_Automation_DEV\98_TEST_RIP\` (never the real ones).
6. Write the rollback kit (Appendix H): how to disable DEV workflow, restore backups, revert config.
7. Test the kill switch: drop a stub, confirm nothing runs with `KILL_SWITCH=true`.

**Exit test:** DEV tree exists, backups verified (open one restored file), kill switch proven inert.

**Gate G0 →** sign-off.
**Rollback:** delete `D:\Gravure_Automation_DEV\`; production untouched.

---

### PHASE 1 — THE SPINE: XML CONTRACT + AE INTAKE SKELETON + JOB STATE (Week 1)

**Goal:** Prove a thin end-to-end path: a stub XML creates an AE job and writes a state file — **entirely in DEV**.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| New DEV workflow only? | Yes |
| Watches only DEV folder? | Yes |
| References any prod folder? | No |
| Modifies existing workflow? | No |

**Build steps:**
1. **Freeze the XML contract** (Appendix A/B): job fields, colors array (1–N), geometry, layout, engraving params, automation flags, warnings.
2. Create example stub XML `DEV_STUB_0001.xml` in `DEV\00_JobCards_Intake\`.
3. Create **AE workflow `DEV_01_Intake`** (new, namespaced, **disabled**):
   - Folder Access (watch `DEV\00_JobCards_Intake\`)
   - Create Job
   - Write `_job_state.json` at stages `INTAKE` → `JOB_CREATED`
   - Stub task: copy a marker file to `DEV\06_Approved_For_Cylinder\`
4. Create the AE SmartNames (DEV set) mapped to the contract (Appendix C).
5. Build **job state writer** (Section 7 schema) — AE script writes `_job_state.json` after each task.
6. Build **dashboard foundation**: `dashboard.py` aggregates `DEV\orders\*\ _job_state.json` → `dashboard.html` (pipeline board + job list). Reads only.

**Exit test:** Enable `DEV_01_Intake` → drop stub XML → job appears in AE → `_job_state.json` shows `JOB_CREATED` → dashboard shows the job on the board. Production still untouched.

**Gate G1 →** sign-off.
**Rollback:** disable `DEV_01_Intake`, delete stub, dashboard left idle.

---

### PHASE 2 — PARSER (fills the contract) (Week 1–2)

**Goal:** Real job-card PDF → real XML → AE job, still DEV only.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| Reads prod job cards by **copy**? | Yes (copy to DEV first) |
| Writes only to DEV `orders\`? | Yes |
| Connects to any prod system? | No |

**Build steps:**
1. Finalize parser (`engine\parse_jobcard.py`) against the frozen contract.
2. Add `rules.json` in `DEV\99_AE_Master_Resources\CylinderSpecs\`.
3. Wire AE **`DEV_02_Parse`**: on new PDF in DEV intake → run parser → write master + per-cylinder XML + `_job_state.json` stage `PARSE` → `JOB_CREATED`.
4. Copy 10 historical job cards into DEV intake; parse all.
5. Warnings surfaced into state + dashboard.

**Exit test:** 10 cards → 100% valid XML, correct cylinder counts (1–9), zero prod writes, dashboard shows parsed params.

**Gate G2 →** sign-off.
**Rollback:** disable `DEV_02_Parse`; AE job creation can still be driven by hand XML.

---

### PHASE 3 — ARTPRO+ NODE (Week 2–3)

**Goal:** Add ArtPro+ headless steps (cleanup, ink map, trap, eyemark) to DEV pipeline using **new** action lists.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| New action lists only (not editing existing)? | Yes |
| Output to DEV folder? | Yes |
| Existing ArtPro+ lists still intact/used by prod? | Yes |

**Build steps:**
1. Create **new** action lists in `DEV\99_AE_Master_Resources\ActionLists\`:
   - `01_Preflight_And_Cleanup`
   - `02_Ink_Mapping_And_Sequence`
   - `03_Trap_<Substrate>_<Side>`
   - `04_Add_EyeMark`
2. Add AE tasks `DEV_03a..03d` (each behind its feature flag).
3. Each task updates `_job_state.json` stage + records applied params.
4. Run 15 historical jobs in DEV; inspect traps/choke/eye-marks at 400%.

**Exit test:** 15 jobs trapped correctly; warnings logged; dashboard shows per-stage params; production lists untouched.

**Gate G3 →** sign-off.
**Rollback:** disable ArtPro+ tasks; pipeline stops after parser; manual ArtPro+ continues.

---

### PHASE 4 — PHOTOSHOP NODE (Week 3)

**Goal:** Insert image prep via a **separate** droplet and separate output folder.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| New droplet (not overwriting existing)? | Yes |
| Output to DEV `03_Temp_Photoshop\`? | Yes |
| Existing droplet untouched? | Yes |

**Build steps:**
1. Create `DEV_Gravure_Prep.exe` droplet (separate name).
2. Add AE task `DEV_04_Photoshop` (feature flag) → run droplet on extracted rasters → re-link.
3. Update state stage `PHOTOSHOP` with image count + errors.
4. Test 20 images; pressman reviews vs current output.

**Exit test:** 20 images pass; no popups; DEV droplet only; prod droplet untouched.

**Gate G4 →** sign-off.
**Rollback:** disable PS task; images pass through unprocessed (manual prep continues).

---

### PHASE 5 — WORKFLOW 2 + NAVIGATOR HANDOFF (Week 3–4)

**Goal:** Split/mirror/S&R/export → 1-bit TIFFs → submit to a **TEST** RIP folder only.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| Split/mirror/S&R are new lists? | Yes |
| TIFF export to DEV `07_Engraver_RIP_HotFolder\`? | Yes |
| Navigator submit goes to **TEST** RIP only? | Yes |
| Any drop to real RIP folder? | **No** (except supervised test window) |

**Build steps:**
1. New action lists: `05_Split_To_SingleColor`, `06_Mirror_If_Reverse`, `07_StepAndRepeat`, `08_Export_Separations_2540`, `09_Navigator_Preflight`.
2. Add AE tasks `DEV_05a..05e`; feature flags.
3. Build per-cylinder package (`JobTicket.xml` + TIFFs + preview) into `DEV\08_Navigator_Input\`.
4. **Submission to TEST RIP only** (`DEV\98_TEST_RIP\`), behind `navigator_submit=false` until a supervised test window; then flip true briefly with operator present.
5. Verify naming, resolution, separations.

**Exit test:** TIFFs valid; TEST RIP accepts package; real RIP folders never touched outside the supervised window.

**Gate G5 →** sign-off.
**Rollback:** disable submit; disable split; pipeline stops at trapped PDF.

---

### PHASE 6 — PROOF & CLIENT APPROVAL (Week 4)

**Goal:** Watermarked proof + Share & Approve loop on test jobs.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| Proofs go to DEV `05_Client_Proofs\`? | Yes |
| S&A uses test project / test client? | Yes |
| Live client list untouched? | Yes |

**Build steps:**
1. Add proof export task (watermarked, header with job/colors/substrate/side) behind `proof` flag.
2. Configure S&A test connection; approval → sets state `APPROVED`, reject → `EXCEPTION`.
3. Test approve/reject on 2 dummy clients.

**Exit test:** Approve triggers next stage; reject routes to exceptions; no live client contacted.

**Gate G6 →** sign-off.
**Rollback:** disable S&A; manual proof continues.

---

### PHASE 7 — REPEAT ORDER AUTOMATION (Week 5)

**Goal:** `OrderType=REPEAT` pulls archived master, skips prep, goes to S&R.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| Repeat archive is DEV copy? | Yes |
| Skips Photoshop/ArtPro+ correctly? | Yes |
| Uses feature flag `repeat`? | Yes |

**Build steps:**
1. Add router in `DEV_01/02`: if REPEAT → pull `DEV\02_Repeat_Archive\<PrevJob>_Master.pdf`.
2. Ensure it jumps to split/S&R, not full prep.
3. Test 10 repeat cards vs their masters.

**Exit test:** 10 repeats reproduce master identically; zero prep steps.

**Gate G7 →** sign-off.
**Rollback:** disable `repeat`; repeats treated as NEW.

---

### PHASE 8 — DASHBOARD COMPLETION (Week 5)

**Goal:** Full per-job end-to-end visibility + rollout control.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| Dashboard is read-only? | Yes |
| Reads only DEV/SHADOW state files? | Yes |
| No writes to production? | Yes |

**Build steps:** complete the dashboard (Section 7): pipeline board, job detail (all params + decisions + artifacts + QC), exceptions queue, KPIs, rollout/gate status.

**Exit test:** Every DEV/SHADOW job visible with correct stage & parameters.

**Gate G8a →** sign-off.

---

### PHASE 9 — SHADOW MODE (Week 5–6)

**Goal:** Run the full DEV pipeline on ≥20 **real** job cards alongside manual production; compare outputs; never submit to real RIP.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| Uses copies of real jobs? | Yes |
| Outputs to DEV only? | Yes |
| Never touches real RIP/engraver? | Yes |
| Manual production unaffected? | Yes |

**Build steps:**
1. `MODE=SHADOW`; copy real cards/artwork to DEV; run full pipeline.
2. Compare automated vs manual: traps, choke, separations, geometry, params.
3. Record discrepancies; tune `rules.json`/action lists.
4. Dashboard shows shadow vs manual comparison.

**Exit test:** ≥20 jobs match manual within tolerance (traps, sep count, params); discrepancies documented & resolved.

**Gate G8 →** readiness for cutover.
**Rollback:** stay in shadow; production never at risk.

---

### PHASE 10 — GATED CUTOVER (Week 6+, family by family)

**Goal:** Move one job family from manual to automated, live, with instant rollback.

**Prod-Impact Check:**
| Check | Answer |
|-------|--------|
| Only allowlisted family goes live? | Yes |
| Kill switch tested? | Yes |
| Rollback rehearsed? | Yes |
| Backup current state? | Yes |

**Build steps:**
1. Choose **one** low-risk family (e.g., `4C_BOPP_PACKAGING`, simple geometry).
2. Set `MODE=LIVE`, add family to `LIVE_ALLOWLIST`, enable only the needed flags.
3. Enable pipeline to write to **production** folders for that family only (first prod write — the gate to G9).
4. Monitor first 5 jobs with operator present; compare to manual.
5. Clean up DEV namespacing carefully (this is the only phase that touches prod; all changes still additive/reversible).

**Exit test:** 5 consecutive live jobs pass QC; no production exceptions attributable to automation.

**Gate G9 →** expand family by family (one at a time), each with its own mini-gate.

**Rollback (per family):** remove family from `LIVE_ALLOWLIST`, disable flags, REVERT to manual; production flow resumes.

---

### PHASE 11 — OPERATIONS & ROLLBACK DRILLS (Ongoing)

- Daily: exceptions queue, dashboard KPI review, kill-switch sanity.
- Weekly: backup DEV+PROD resources, review QC trends, one rollback drill per month.
- Monthly: curve/parameter tuning from measurement feedback; gate review; capacity vs machine routing.

---

## 📊 SECTION 7 — END-TO-END PER-JOB DASHBOARD

### 7.1 Job State File (single source of truth per job)
Path: `<job folder>\_job_state.json` — written by AE after every stage.

```json
{
  "jobNo": "KG2627070276",
  "jobName": "TAJ ATTA 5KG",
  "customer": "PRINTEN ENTERPRISE",
  "mode": "DEV",                          // DEV | SHADOW | LIVE
  "createdAt": "2026-12-11T10:00:00",
  "currentStage": "ARTPRO_TRAP",
  "stageStatus": "RUNNING",               // PENDING|RUNNING|DONE|FAILED|SKIPPED
  "overallStatus": "IN_PROGRESS",         // IN_PROGRESS|DONE|EXCEPTION
  "machine": "Ohio_GT",                   // selected machine
  "ripFolder": "RIP_500",
  "gate": "G3",
  "warnings": ["Screen ruling defaulted to 60 LPI"],
  "parameters": {
    "substrate": "LDPE_WHITE",
    "printSide": "REVERSE",
    "mirrorRequired": true,
    "colors": 4,
    "inkSequence": ["BLACK","CYAN","MAGENTA","YELLOW"],
    "screenRuling": 60,
    "cellAngle": 45,
    "cellDepth": 35,
    "wallAngle": 130,
    "channel": "Open",
    "whiteInk": false,
    "whiteChoke": 0,
    "trapWidth": 0.15,
    "lanes": 1,
    "repeats": 1,
    "cylinder": {"dia": 146.42, "circumference": 460.0, "length": 740.0, "engraveWidth": 660.0, "bore": 89.0, "keyway": "8x4 PA"}
  },
  "stages": [
    {"stage":"INTAKE","status":"DONE","at":"2026-12-11T10:00:01","by":"AE","note":"card received"},
    {"stage":"PARSE","status":"DONE","at":"2026-12-11T10:00:05","by":"parser","note":"4 colors, RIP_500"},
    {"stage":"JOB_CREATED","status":"DONE","at":"2026-12-11T10:00:06","by":"AE"},
    {"stage":"WAIT_ART","status":"DONE","at":"2026-12-11T10:12:00","by":"AE"},
    {"stage":"PREFLIGHT","status":"DONE","at":"2026-12-11T10:14:00","by":"AE"},
    {"stage":"PHOTOSHOP","status":"DONE","at":"2026-12-11T10:18:00","by":"droplet","note":"12 images"},
    {"stage":"ARTPRO_CLEANUP","status":"DONE","at":"2026-12-11T10:20:00","by":"ArtPro+"},
    {"stage":"ARTPRO_INKMAP","status":"DONE","at":"2026-12-11T10:21:00","by":"ArtPro+"},
    {"stage":"ARTPRO_TRAP","status":"RUNNING","at":"2026-12-11T10:22:00","by":"ArtPro+"}
  ],
  "artifacts": {
    "masterXml": "orders/KG2627070276/KG2627070276_master.xml",
    "trappedPdf": "DEV/06_Approved_For_Cylinder/KG2627070276_trapped.pdf",
    "tiffs": [],
    "proofPdf": null
  },
  "qc": { "diffReport": null, "status": "PENDING" },
  "metrics": { "cycleMinutes": null, "touches": 0 }
}
```

### 7.2 Dashboard Views

| View | Shows | For |
|------|-------|-----|
| **Pipeline Board** | Columns = stages; cards = jobs; move as stages complete | Operators |
| **Job Detail** | All parameters applied, every stage & time, decisions, warnings, artifact links, QC | Supervisor / audit |
| **Exceptions** | All jobs in `EXCEPTION`, with failing stage & reason | Senior operator |
| **KPI Strip** | Jobs today, avg cycle time, automation %, exceptions, touches/job | Manager |
| **Rollout Control** | Current MODE, enabled flags, LIVE allowlist, last gate passed | You (owner) |
| **Job Trace** | One-job end-to-end timeline (for any customer inquiry) | Sales / QC |

### 7.3 How it's built (lightweight, read-only)
- AE writes `_job_state.json` at each stage (already part of every phase).
- `dashboard.py` (DEV) scans `orders\*\ _job_state.json` → builds `dashboard.html`.
- Serve the HTML read-only on the LAN (simple file share or tiny web server).
- Optional later: Power BI / Excel connected to the same JSON/CSV export.
- **Dashboard never writes to production** — read-only by design.

### 7.4 Dashboard acceptance
- Every job has a state file.
- Every stage transition appears with timestamp + params.
- Artifacts link to the actual files.
- Exceptions are visible within one refresh (≤15 s).
- Rollout panel reflects `automation_flags.json` truthfully.

---

## 🔐 SECTION 8 — CHANGE CONTROL & ROLLBACK PLAYBOOK

### 8.1 Change record (one row per change)
| Change ID | Phase | What | File/Folder touched | Backup path | Rollback step | Verified |
|-----------|-------|------|---------------------|-------------|---------------|----------|

### 8.2 Rollback playbook (per component)
| Component | How to disable instantly | How to fully revert |
|-----------|--------------------------|---------------------|
| AE DEV workflow | Set feature flag `false` / disable workflow | Delete `DEV_*` workflow |
| Parser | `parser=false` | Remove DEV task |
| ArtPro+ node | `artpro_*=false` | Delete new `.aplist` files (prod lists untouched) |
| Photoshop node | `photoshop=false` | Remove DEV droplet |
| Navigator submit | `navigator_submit=false` + `KILL_SWITCH` | Remove submit task |
| Proof/S&A | `proof=false` | Disconnect test S&A |
| Repeat | `repeat=false` | Disable router branch |
| Dashboard | stop `dashboard.py` | Delete HTML/script |
| **Everything** | `KILL_SWITCH=true` | Return to manual; prod never altered |

### 8.3 Pre-gate production-impact checklist (run before every gate)
- [ ] No file written outside `D:\Gravure_Automation_DEV\`
- [ ] No existing AE workflow modified (diff check)
- [ ] No existing Action List/droplet modified (hash check)
- [ ] No drop into real RIP folder (outside supervised window)
- [ ] Kill switch tested this phase
- [ ] Rollback steps written and rehearsed
- [ ] Backup taken before any prod-adjacent change

---

## 🗂️ SECTION 9 — REVISED SEQUENCE (AT A GLANCE)

```
P0  Safety & Baseline ....................... Gate G0
P1  Spine: folders + XML contract + AE intake + job state + dashboard foundation ... G1
P2  Parser ................................ Gate G2
P3  ArtPro+ node .......................... Gate G3
P4  Photoshop node ........................ Gate G4
P5  Workflow 2 + Navigator (TEST RIP) ..... Gate G5
P6  Proof + Approval ...................... Gate G6
P7  Repeat automation ..................... Gate G7
P8  Dashboard completion .................. G8a
P9  Shadow mode (≥20 real jobs) ........... Gate G8
P10 Gated cutover (family by family) ...... Gate G9
P11 Operations & rollback drills ......... ongoing
```

**Why spine first (not XML last):** the XML contract + AE intake + job state are the backbone. Building them first proves integration immediately and gives the dashboard something to show from week 1. Photoshop and ArtPro+ become “muscles” attached to a working spine.

---

## ❓ SECTION 10 — DECISIONS TO CONFIRM BEFORE P1

| # | Decision | Needed by |
|---|----------|-----------|
| 1 | Screen ruling source (job card field vs product→ruling map) | P2 |
| 2 | White choke policy (all whites vs backing only) | P3 |
| 3 | Navigator input format (JDF / XML / PDF+sidecar) | P5 |
| 4 | Test RIP folder availability (dedicated or maintenance window) | P0/P5 |
| 5 | ArtPro+ headless license on server | P3 |
| 6 | Machine routing final (Ohio GT vs Gravostar per family) | P5 |
| 7 | ERP custom fields availability | P2 |
| 8 | Dashboard hosting (share vs tiny web server) | P8 |

---

## 📚 APPENDIX A — XML CONTRACT (MASTER) — summary
Job: JobNumber, JobName, OrderType, Customer, ShipTo, dates, TotalCylinders, PrintSide, Substrate, ProofOn, InkSequence.
Colors[]: seq, row, name, type (Process/Spot/White_Backing/Technical), ink, cylinder, abbrev.
Cylinders[]: id, seq, code, color, inkType.
CylinderGeometry: circumference, diameter, MSDia, length, engraveWidth, addWidth, boreOD, keyway(W/D/Type/Angle), copper.
Layout: lanes, repeats, designW, designH, eyeMarkPosition.
EngravingParameters: resolution, screenRuling, cellAngle, cellDepth, wallAngle, landWidth, qualityMode, RIPFolder, (optional cellGeometry, channel, elongation).
Trapping: globalTrapWidth, whiteChoke.
Automation: mirrorRequired, whiteInkRequired, whiteChokeRequired.
QualityControl: proofRequired, proofSubstrate, firstArticle.

## 📚 APPENDIX B — XML CONTRACT (PER-CYLINDER) — summary
Same core + CylinderCode, CylinderSequence, SingleColor, InkName, InkType; one separation per file.

## 📚 APPENDIX C — AE SMARTNAMES (DEV set)
`[XML_JobNo] [XML_JobName] [XML_OrderType] [XML_PrevJob] [XML_Customer] [XML_ShipTo] [XML_Substrate] [XML_PrintSide] [XML_Circumference] [XML_WebWidth] [XML_CylLength] [XML_Lanes] [XML_Repeats] [XML_EyeMarkPos] [XML_InkSequence] [XML_Ruling] [XML_RIPFolder] [XML_MirrorRequired] [XML_WhiteChokeRequired] [XML_HasWhite] [XML_CylinderCount] [XML_Colors]`
Folder paths: `[RIP_500_Path] [RIP_1000_Path] [RIP_2000_Path]` (DEV point to TEST RIP until G5).

## 📚 APPENDIX D — RULES & PARAMETERS
See `engine\rules.json` (single source of truth). Includes: RIP routing bands, substrate depth/angle tables, GSM↔LPI, high-volume presets, cell-angle rules, channel rules, abbreviations, engraving-time & stylus-wear.

Reference tables (Stylus 120°, Daetwyler GS 2215 HS supports Hexagonal/Elongated/Hybrid AM/FM; Ohio GT mostly Quadrangular):
| Substrate | Ruling | Angle | Depth | Channel | Trap | White choke |
|-----------|--------|-------|-------|---------|------|-------------|
| BOPP/PET | 60 | 45° | 35µm | Open | 0.20 | 0.20 (white ink) |
| LDPE-White | 60 | 45° | 35µm | Open | 0.20 | 0.00 |
| Paper | 60 | 30° | 40µm | Open | 0.25 | N/A |
| Wallpaper | 120 | 40° | 26µm | Open/Hybrid | 0.12 | 0.15 |
| Sunmica | 150–200 | 30–40° | 20–24µm | Hex/Elongated/Hybrid | 0.10 | 0.10 |

## 📚 APPENDIX E — MACHINE ROUTING (confirm after license check)
| Job family | Machine | Notes |
|------------|---------|-------|
| 4C packaging (BOPP/PET/LDPE) | Ohio GT | speed/cost |
| Labels / cosmetics (100–120) | Ohio GT (RIP_1000) | |
| Wallpaper (pattern+emboss) | Daetwyler (if CellMaster) | emboss sync |
| Sunmica / decor (wood/stone) | Daetwyler (if CellMaster hex/elongated) | quality |
| Security / 150+ | Daetwyler (CellMaster Pro) | stochastic |
| Repeat (same machine as original) | same machine | consistency |

> Gate rule: do not route decor to Daetwyler until CellMaster license is verified; default to Ohio GT + workaround otherwise.

## 📚 APPENDIX F — DEV FOLDER TREE
```
D:\Gravure_Automation_DEV\
├── 00_JobCards_Intake\
├── 01_Customer_Raw_Art\
├── 02_Repeat_Archive\
├── 03_Temp_Photoshop\In\  Out\
├── 04_Review_Exceptions\
├── 05_Client_Proofs\
├── 06_Approved_For_Cylinder\
├── 07_Engraver_RIP_HotFolder\
├── 08_Navigator_Input\
├── 98_TEST_RIP\                (safe test RIP)
├── orders\                     (parser output + _job_state.json)
├── 99_AE_Master_Resources\
│   ├── ActionLists\  Photoshop\  CylinderSpecs\  Templates\  ICC_Profiles\
├── automation_flags.json
├── dashboard.py
└── _backup\<date>\
```

## 📚 APPENDIX G — JOB STATE SCHEMA
See Section 7.1. Fields mandatory: jobNo, mode, currentStage, stageStatus, overallStatus, parameters, stages[], artifacts, qc, warnings.

## 📚 APPENDIX H — ROLLBACK KIT CONTENTS
1. Feature-flag OFF list per phase.
2. Backup restore instructions (AE workflow import, Action List restore).
3. Kill-switch test procedure.
4. Emergency contact + escalation.
5. "Return to manual" one-pager for operators.

---

## 📝 CHANGE LOG
| Version | Date | Changes |
|---------|------|---------|
| 1.0 | 2026-12-11 | Initial tool-first plan |
| **2.0** | 2026-12-11 | Production-safe isolation, gated phases + fallback, feature flags/kill switch, per-job dashboard, spine-first sequence; removed old `IMPLEMENTATION_PLAN.md` |

**END OF DOCUMENT**