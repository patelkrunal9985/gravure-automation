# PHASE 1 — DASHBOARD v3 REDESIGN: INTAKE SCREEN + AUTH + LOCAL/NAS SWITCH
Version 1.0  |  2026-07-28

This is the **only** deliverable for Phase 1. No agent code, no Artpro automation,
no Navigator — just the Dashboard v3 frontend with authentication, role-based
menus, the Intake screen, and a Local/NAS path selector that writes to the
chosen root.

──────────────────────────────────────────────────────────────────────────────
1. SCOPE (what Phase 1 delivers)
──────────────────────────────────────────────────────────────────────────────

✅ Login page (username/password, JWT session)
✅ Role-based sidebar menu (roles: `supervisor`, `intake`, `prepress`, `qc`, `cs`, `engraving`)
✅ User profile modal (name, role, avatar, password change)
✅ Settings modal: **Storage Mode** → `Local` (desktop) | `NAS` (UNC) + path inputs
✅ Intake screen (`#intake`):
   - SO input → FETCH & VERIFY → result panel → OVERRIDE & CREATE
   - Creates folders on selected root (Local/NAS)
   - Writes XML + `_job_state.json` + Audit Log to chosen location
✅ Folder access buttons: **OPEN XML FOLDER**, **OPEN CUSTOMER FILES**, **OPEN KREATIV FILES** — open `file://` URI for Local, `\\UNC\` for NAS
✅ Audit Log viewer (global, filterable)
✅ Persisted settings in `localStorage` (storage mode, paths, theme)
✅ All existing v3 views preserved (Jobs, Machines, Exceptions, Rollout, Work Queue, Stage Policy, Job Detail, Stage Monitor, Audit Log)

❌ NO agent backend — Dashboard calls ERP directly via CORS (dev) or a tiny
   same-origin proxy (prod). XML generation uses the existing `parse_jobcard.py`
   logic ported to TypeScript or called via a `/api/build-xml` endpoint on a
   minimal Node/Python shim.
❌ NO Artpro/Navigator/Photoshop integration.

──────────────────────────────────────────────────────────────────────────────
2. ARCHITECTURE (frontend-only for Phase 1)
──────────────────────────────────────────────────────────────────────────────

┌────────────────────────────────────────────────────────────────────────────┐
│                         DASHBOARD v3 (single HTML file)                    │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐       │
│  │   Auth      │  │   Settings  │  │   Intake    │  │   Views     │       │
│  │  (login,    │  │  (Local/    │  │  (SO → ERP  │  │  (Jobs,     │       │
│  │   JWT,      │  │   NAS,      │  │   → XML →   │  │   Machines, │       │
│  │   roles)    │  │   paths)    │  │   folders)  │  │   etc.)     │       │
│  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘  └──────┬──────┘       │
│         │                │                │                │              │
│         └────────────────┴────────────────┴────────────────┘              │
│                              │                                            │
│                    ┌─────────▼─────────┐                                  │
│                    │   ERP REST API    │  (krunal.kreativgravures.com)   │
│                    │   /api/resource/  │                                  │
│                    │   Sales Order     │                                  │
│                    └───────────────────┘                                  │
│                              │                                            │
│                    ┌─────────▼─────────┐                                  │
│                    │  Local File System│  (via file:// or \\UNC\)        │
│                    │  (Desktop/NAS)    │                                  │
│                    └───────────────────┘                                  │
└────────────────────────────────────────────────────────────────────────────┘

Tech stack: **single `dashboard_mockup_v3.html`** — vanilla ES modules, no build step.
- Auth: JWT stored in `sessionStorage` (access) + `localStorage` (refresh)
- ERP calls: `fetch()` with `Authorization: token <key>:<secret>` (from Settings)
- File system: `file://` URIs for Local; `\\UNC\` for NAS (both open in Explorer)
- XML generation: port `build_from_erp.py` logic to TypeScript (runs in browser)
- State: reactive store (tiny Pub/Sub) → re-renders views

──────────────────────────────────────────────────────────────────────────────
3. AUTHENTICATION & ROLES
──────────────────────────────────────────────────────────────────────────────

Users (stored in `localStorage` for Phase 1; replaceable by real backend later)

```json
{
  "users": [
    { "username": "admin", "passwordHash": "sha256...", "role": "admin", "name": "System Admin" },
    { "username": "intake1", "passwordHash": "sha256...", "role": "intake", "name": "Intake Operator" },
    { "username": "artpro1", "passwordHash": "sha256...", "role": "artpro", "name": "Artpro Operator" },
    { "username": "photoshop1", "passwordHash": "sha256...", "role": "photoshop", "name": "Photoshop Operator" },
    { "username": "qc1", "passwordHash": "sha256...", "role": "qc", "name": "QC Inspector" },
    { "username": "cs1", "passwordHash": "sha256...", "role": "cs", "name": "Customer Service" },
    { "username": "engraving1", "passwordHash": "sha256...", "role": "engraving", "name": "Engraving Supervisor" }
  ]
}
```

**Role hierarchy:**
- `admin` — full access + **User Management** (create/edit/delete users, assign roles, reset passwords)
- `supervisor` — (optional, for backward compat) all operational views, no user management
- Operational roles: `intake`, `artpro`, `photoshop`, `qc`, `cs`, `engraving`

Roles → Sidebar visibility:

| Role | Intake | Jobs | Machines | Exceptions | Rollout | Work Queue | Stage Policy | Job Detail | Stage Monitor | Audit Log | Settings | **User Mgmt** |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `admin` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ |
| `supervisor` | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ✅ | ❌ |
| `intake` | ✅ | ✅ | ❌ | ❌ | ❌ | ✅ (own) | ❌ | ✅ | ✅ (intake) | ✅ | ✅ (storage) | ❌ |
| `artpro` | ❌ | ✅ | ❌ | ❌ | ❌ | ✅ (artpro) | ❌ | ✅ | ✅ (artpro stages) | ✅ | ❌ | ❌ |
| `photoshop` | ❌ | ✅ | ❌ | ❌ | ❌ | ✅ (photoshop) | ❌ | ✅ | ✅ (photoshop) | ✅ | ❌ | ❌ |
| `qc` | ❌ | ✅ | ❌ | ❌ | ❌ | ✅ (qc) | ❌ | ✅ | ✅ (qc) | ✅ | ❌ | ❌ |
| `cs` | ❌ | ✅ | ❌ | ❌ | ❌ | ✅ (approval) | ❌ | ✅ | ✅ (approval) | ✅ | ❌ | ❌ |
| `engraving` | ❌ | ✅ | ❌ | ❌ | ❌ | ✅ (engraving) | ❌ | ✅ | ✅ (engraving) | ✅ | ❌ | ❌ |

**Work Queue / Stage Monitor mapping per role:**
- `artpro` → sees `ARTPRO_IMPORT` through `ARTPRO_FINAL` + `QC_COMPARE`
- `photoshop` → sees `PHOTOSHOP` + `CLIENT_APPROVAL` + `ARTPRO_FINAL_RECHECK`
- `intake` → sees `INTAKE` + `WAIT_ART`
- `qc` → sees `QC_COMPARE`
- `cs` → sees `CLIENT_APPROVAL`
- `engraving` → sees `NAV_SUBMIT` + `ENGRAVING_MONITOR` + `ENGRAVING_PARAMS` + `ENGRAVING_DONE` + `SHIP`

Login flow:
1. Load `dashboard_mockup_v3.html` → shows **Login overlay** (centered card)
2. Enter username/password → `sha256(password + salt)` → match stored hash
3. On success: generate JWT (HS256, 15 min access / 7 day refresh) → store
4. Decode JWT → `role`, `name` → render sidebar + header avatar
5. Route guard: every hash change checks role → redirect to `#login` if no access

Password change: Profile modal → old + new + confirm → re-hash → update `localStorage`.

**Admin-only: User Management** (in Settings modal, see Section 4)

──────────────────────────────────────────────────────────────────────────────
4. SETTINGS MODAL — STORAGE MODE (Local / NAS)
──────────────────────────────────────────────────────────────────────────────

Trigger: **⚙️ Settings** button in header (visible to all authenticated users)

┌──────────────────────────────────────────────────────────────────────┐
│  SETTINGS                                                            │
├──────────────────────────────────────────────────────────────────────┤
│  Storage Mode        [ Local ● ]  [ NAS ○ ]                          │
│                                                                        │
│  ─── LOCAL (selected) ───                                            │
│  Root Folder         [ C:\Users\patel\Desktop\GravureJobs      ]     │
│  Navigator In Folder [ C:\Users\patel\Desktop\NavigatorIn        ]     │
│                                                                        │
│  ─── NAS (when selected) ───                                         │
│  NAS UNC Root        [ \\SERVER\Share\GravureJobs                ]     │
│  NAS Navigator In    [ \\SERVER\Share\NavigatorIn                  ]     │
│  Domain User         [ DOMAIN\username                           ]     │
│  Domain Password     [ ************ (stored encrypted in IndexedDB) ]   │
│                                                                        │
│  ERP Connection (shared)                                             │
│  ERP Site            [ https://krunal.kreativgravures.com         ]     │
│  API Key             [ ********************                         ]     │
│  API Secret          [ ********************                         ]     │
│                                                                        │
│  [ TEST CONNECTION ]   [ SAVE ]   [ CANCEL ]                         │
└──────────────────────────────────────────────────────────────────────┘

─── USER MANAGEMENT (admin only — tab visible when role=admin) ───
┌──────────────────────────────────────────────────────────────────────┐
│  USERS                                    [ + ADD USER ]             │
├──────────────────────────────────────────────────────────────────────┤
│  Username    | Name              | Role        | Status  | Actions   │
│  ─────────────────────────────────────────────────────────────────  │
│  admin       | System Admin      | admin       | Active  | [EDIT][🔑]│
│  intake1     | Intake Operator   | intake      | Active  | [EDIT][🔑]│
│  artpro1     | Artpro Operator   | artpro      | Active  | [EDIT][🔑]│
│  photoshop1  | Photoshop Operator| photoshop   | Active  | [EDIT][🔑]│
│  qc1         | QC Inspector      | qc          | Active  | [EDIT][🔑]│
│  cs1         | Customer Service  | cs          | Active  | [EDIT][🔑]│
│  engraving1  | Engraving Super.  | engraving   | Active  | [EDIT][🔑]│
│                                                                        │
│  [ + ADD USER ] → Modal:                                            │
│    Username: [____________]  Name: [____________]                    │
│    Role: [admin ▼] [supervisor ▼] [intake ▼] [artpro ▼]             │
│           [photoshop ▼] [qc ▼] [cs ▼] [engraving ▼]                 │
│    Password: [____________]  Confirm: [____________]                │
│    [ CREATE ]  [ CANCEL ]                                            │
│                                                                        │
│  [EDIT] → same modal pre-filled, password optional (leave blank     │
│  to keep current)                                                    │
│  [🔑] → Reset password modal: new + confirm → updates hash          │
│  [DELETE] → confirm → removes user (cannot delete self)             │
└──────────────────────────────────────────────────────────────────────┘

Behaviour:
- Settings saved to `localStorage` key `gravure:v3:settings`
- **Local mode**: paths used directly with `file://` URIs
- **NAS mode**: paths used as UNC; agent (future) will need domain creds
- `TEST CONNECTION`:
  - Local: `fs.existsSync(root)` via a tiny `file:` fetch or Electron shim
  - NAS: attempt `fetch('file://...')` or show "requires agent"
  - ERP: `GET /api/method/frappe.auth.get_logged_user` with key/secret
- On save: all subsequent Intake / folder buttons use selected mode
- **User Management**: only visible/accessible when `role === "admin"`
  - Changes persisted to `localStorage` key `gravure:v3:users`
  - Passwords hashed with `sha256(password + salt)` (Web Crypto API)
  - Admin cannot delete own account or demote own role

──────────────────────────────────────────────────────────────────────────────
5. INTAKE SCREEN (`#intake`) — DETAILED SPEC
──────────────────────────────────────────────────────────────────────────────

Route: `#intake` (sidebar → **Intake** group → **Create from Sales Order**)

┌────────────────────────────────────────────────────────────────────────────┐
│  INTAKE — Create Job from Sales Order                    [👤 Prepress]    │
├────────────────────────────────────────────────────────────────────────────┤
│                                                                            │
│  ┌──────────────────────────────────────────────────────────────────────┐  │
│  │  Sales Order #  [ KG2627070283_____________ ]  [ FETCH & VERIFY ]   │  │
│  └──────────────────────────────────────────────────────────────────────┘  │
│                                                                            │
│  ──────────────────  VERIFICATION RESULT  (hidden until fetch) ─────────  │
│                                                                            │
│  ┌────────────────────────────────────────────────────────────────────┐   │
│  │  ✅ ERP Data Complete                    24 / 24 fields present    │   │
│  │  ✅ Colour Rows Match                    2 rows, declared 2        │   │
│  │  ⚠️ Colour Classification                SP, SP BG → UNKNOWN       │   │
│  │  ⛔ Unresolved Ticket Values             21 total                  │   │
│  │       ─────────────────────────────────────────────────────────    │   │
│  │       MACHINE (6)     : Resolution, CellAngle, CellDepth,          │   │
│  │                         WallAngle, LandWidth, CopperThickness      │   │
│  │       POLICY (10)     : ScreenRuling, ProofOn, EyeMarkPosition,    │   │
│  │                         TrapWidth, QualityMode, WhiteChoke,        │   │
│  │                         ProofRequired, FirstArticle, ColSeq        │   │
│  │       UNKNOWN (5)     : Color.type, Color.ink, CylinderCode,       │   │
│  │                         RIPFolder, WhiteChokeRequired              │   │
│  │       ─────────────────────────────────────────────────────────    │   │
│  │  [ SHOW FULL DETAILS ]  (expands to full table)                    │   │
│  └────────────────────────────────────────────────────────────────────┘   │
│                                                                            │
│  ☐ I accept unresolved values — create ticket anyway                     │
│                                                                            │
│  [ OVERRIDE & CREATE ]  (enabled only when ERP data complete)            │
│  [ CANCEL ]                                                                │
│                                                                            │
│  ──────────────────  CREATION RESULT  (hidden until create) ────────────  │
│                                                                            │
│  ✅ Folders created:                                                        │
│     C:\Users\patel\Desktop\GravureJobs\2627\July\PRINTEN ENTERPRISE\      │
│     KG2627070283\{Artpro Approved,Kreativ Files,Customer Files,XML}      │
│  ✅ XML written: KG2627070283_master.xml, 2 cylinder XMLs, erp_source.json│
│  ✅ _job_state.json created (stage=INTAKE, status=CREATED)               │
│  ✅ Audit Log entry appended                                              │
│                                                                            │
│  [ OPEN XML FOLDER ]  [ OPEN CUSTOMER FILES ]  [ GO TO JOB DETAIL ]      │
└────────────────────────────────────────────────────────────────────────────┘

Flow:
1. User enters SO → **FETCH & VERIFY**
2. Dashboard:
   - Reads ERP credentials from Settings
   - `GET /api/resource/Sales Order/{so}?fields=[...]` + child tables
   - Runs verification logic (port of `verify_sales_order.py` to TS)
   - Shows result panel
3. If ERP data complete → **OVERRIDE & CREATE** enabled
4. On create:
   - Determines root from Settings (Local/NAS)
   - Builds folder path: `{root}/{YY}/{MMMM}/{customer}/{SO}/`
   - Creates 4 subfolders (idempotent)
   - Generates XML (port of `build_from_erp.py` → TS)
   - Writes files via **File System Access API** (Local) or shows
     "requires agent" toast (NAS — Phase 2)
   - Creates `_job_state.json` + appends Audit Log
   - Shows result with **OPEN FOLDER** buttons

──────────────────────────────────────────────────────────────────────────────
6. FOLDER ACCESS FROM DASHBOARD
──────────────────────────────────────────────────────────────────────────────

Every job tile (in Work Queue, Job Detail, Stage Monitor) gets context buttons
based on current storage mode:

| Button | Local (`file://`) | NAS (`\\UNC\`) |
|---|---|---|
| **OPEN XML FOLDER** | `file:///C:/Users/.../KG2627070283/XML` | `\\SERVER\Share\GravureJobs\2627\July\...\KG2627070283\XML` |
| **OPEN CUSTOMER FILES** | `file:///C:/Users/.../Customer Files` | `\\SERVER\Share\...\Customer Files` |
| **OPEN KREATIV FILES** | `file:///C:/Users/.../Kreativ Files` | `\\SERVER\Share\...\Kreativ Files` |
| **OPEN ARTPRO APPROVED** | `file:///C:/Users/.../Artpro Approved` | `\\SERVER\Share\...\Artpro Approved` |

Implementation:
- Buttons call `window.open(uri, '_blank')` → OS opens Explorer/Finder
- For NAS: URI is `file://///SERVER/Share/...` (5 slashes) or `\\SERVER\Share\...`
  (let OS handle)
- If File System Access API available (Chrome/Edge), can also use
  `showDirectoryPicker()` for a native picker

──────────────────────────────────────────────────────────────────────────────
7. AUDIT LOG VIEWER (enhanced)
──────────────────────────────────────────────────────────────────────────────

Route: `#audit` (sidebar → **Audit Log**)

Features:
- Global log (all jobs) + per-job filter
- Columns: Timestamp, Event, SO, User, Details
- Filters: date range, event type, user, SO search
- Pagination (50 rows/page)
- Export CSV button
- Reads from `localStorage` key `gravure:v3:audit` (array of entries)
- Each Intake create / folder open / stage change appends entry

──────────────────────────────────────────────────────────────────────────────
8. USER PROFILE MODAL
──────────────────────────────────────────────────────────────────────────────

Header avatar click → modal:

┌──────────────────────────────────────────────────────────────────────┐
│  PROFILE — Prepress Lead                    [⚙️ Settings] [🚪 Logout] │
├──────────────────────────────────────────────────────────────────────┤
│  Username: prepress1                                                   │
│  Role:     prepress                                                    │
│  Name:     Prepress Lead                                               │
│                                                                        │
│  ─── Change Password ───                                               │
│  Current Password  [ ******** ]                                        │
│  New Password      [ ******** ]                                        │
│  Confirm Password  [ ******** ]                                        │
│  [ UPDATE PASSWORD ]                                                   │
└──────────────────────────────────────────────────────────────────────┘

──────────────────────────────────────────────────────────────────────────────
9. PERSISTENCE (localStorage keys)
──────────────────────────────────────────────────────────────────────────────

| Key | Content |
|---|---|
| `gravure:v3:auth` | `{ accessToken, refreshToken, expiresAt }` |
| `gravure:v3:users` | User[] (hashed passwords) — seeded on first load |
| `gravure:v3:settings` | `{ mode: "local|nas", localRoot, localNavIn, nasRoot, nasNavIn, nasUser, nasPassEnc, erpSite, erpKey, erpSecret }` |
| `gravure:v3:audit` | AuditEntry[] (append-only, max 10000) |
| `gravure:v3:theme` | `"light" | "dark"` |

──────────────────────────────────────────────────────────────────────────────
10. FILE STRUCTURE (single HTML, modular ES modules via `<script type=module>`)
──────────────────────────────────────────────────────────────────────────────

`dashboard_mockup_v3.html` — contains all modules inline (or external .js files
loaded as modules). No build step.

Modules (internal to the HTML):
```
auth.js           → login, JWT, role guard, profile
settings.js       → Settings modal, localStorage, test connection
intake.js         → Intake screen, ERP fetch, verification, XML gen, folder create
audit.js          → Audit Log viewer, filters, export
store.js          → Tiny reactive store (Pub/Sub) for cross-view state
router.js         → Hash-based routing (#login, #intake, #jobs, #audit, ...)
ui.js             → Shared components (modal, toast, table, badge, button)
erp.js            → ERP REST client (fetch wrapper, auth header)
xml.js            → Port of build_from_erp.py → TypeScript (pure functions)
fs.js             → File System Access API wrapper + UNC fallback
```

──────────────────────────────────────────────────────────────────────────────
11. ERP INTEGRATION (browser-direct, CORS)
──────────────────────────────────────────────────────────────────────────────

Frappe REST endpoints used:
- `GET /api/method/frappe.auth.get_logged_user` — test credentials
- `GET /api/resource/Sales Order/{name}?fields=[...]` — fetch SO with child tables
  - Fields: all `REQUIRED` from `verify_sales_order.py` + `custom_color_details`,
    `custom_proofing_details`, `custom_engraving_details`, `shipping_address`
- `GET /api/resource/Address/{name}` — resolve shipping address if needed

CORS: ERP must allow `Origin: http://localhost:xxxx` (dev) or the production
Dashboard domain. Add to `frappe.website.doctype.website_settings.website_settings`
→ `allow_cors: "*"` or specific origin.

Auth header on every request:
```
Authorization: token <api_key>:<api_secret>
```
(from Settings modal, stored encrypted in `localStorage` via Web Crypto API)

──────────────────────────────────────────────────────────────────────────────
12. XML GENERATION (browser-port of build_from_erp.py)
──────────────────────────────────────────────────────────────────────────────

Pure TypeScript functions (no Node APIs):
- `salesOrderToFields(so: SalesOrder, rules: Rules): Fields`
- `buildJob(fields: Fields, rules: Rules): Job`
- `buildMasterXml(job: Job, rules: Rules): string`
- `buildCylinderXml(job: Job, color: Color, rules: Rules): string`
- `buildSummary(job: Job): string`

Rules loaded from embedded `rules.json` (same as engine) — includes
`machine` + `shopPolicy` with `verified: false` (unchanged from Phase 0).

Output: writes 5 files to `{SO}/XML/`:
- `{SO}_master.xml`
- `{SO}_CYL{n}_{abbrev}.xml` (one per colour)
- `{SO}_erp_source.json` (raw SO for replay)
- `{SO}_summary.md`
- `_job_state.json` (in SO root)

──────────────────────────────────────────────────────────────────────────────
13. LOCAL vs NAS FILE WRITES
──────────────────────────────────────────────────────────────────────────────

**Local (File System Access API — Chrome/Edge 86+)**
```ts
const dirHandle = await window.showDirectoryPicker({ startIn: rootHandle });
const soHandle = await dirHandle.getDirectoryHandle(soPath, { create: true });
const xmlHandle = await soHandle.getDirectoryHandle('XML', { create: true });
for (const [name, content] of files) {
  const fh = await xmlHandle.getFileHandle(name, { create: true });
  const ws = await fh.createWritable();
  await ws.write(content);
  await ws.close();
}
```
- First run: user picks `GravureJobs` root via picker → handle stored in
  `IndexedDB` (permission persisted)
- Subsequent runs: reuse handle → no prompt

**NAS (Phase 1: show path + toast "requires agent")**
- Dashboard computes UNC path
- Shows toast: "NAS write requires gravure-agent (Phase 2). Path copied to clipboard."
- Button **COPY PATH** → `navigator.clipboard.writeText(uncPath)`
- User pastes into Explorer / runs agent manually later

**Future (Phase 2):** Dashboard calls `POST /intake/create` on agent → agent writes.

──────────────────────────────────────────────────────────────────────────────
14. ACCEPTANCE CRITERIA (Phase 1 complete when)
──────────────────────────────────────────────────────────────────────────────

1. Open `dashboard_mockup_v3.html` → Login page → valid credentials → Dashboard loads
2. Sidebar shows only items for logged-in role
3. **Settings** modal opens → toggle Local/NAS → paths editable → **TEST CONNECTION** works
4. **Intake** screen: enter real SO (e.g., `KG2627070283`) → **FETCH & VERIFY** shows
   correct green/amber/red breakdown
5. **OVERRIDE & CREATE** → folders created on Desktop → 5 XML files + `_job_state.json`
   + Audit Log entry appear in correct locations
6. **OPEN XML FOLDER** / **OPEN CUSTOMER FILES** buttons open Explorer at correct path
7. **Audit Log** viewer shows the INTAKE_CREATED entry with timestamp + user
8. **Profile** modal → change password → next login works with new password
9. Refresh page → session restored from `localStorage` (no re-login)
10. Role switch (logout → login as different role) → sidebar updates correctly
11. **Admin login** → Settings → **User Management** tab visible → can add/edit/delete users,
    assign roles (`admin`, `supervisor`, `intake`, `artpro`, `photoshop`, `qc`, `cs`, `engraving`),
    reset passwords → new user can log in immediately
12. Non-admin roles → **User Management** tab NOT visible in Settings

──────────────────────────────────────────────────────────────────────────────
15. OUT OF SCOPE (explicitly NOT in Phase 1)
──────────────────────────────────────────────────────────────────────────────

- gravure-agent (Phase 2)
- Artpro+ automation (Phase 3+)
- Navigator/Collage integration (Phase 4)
- Photoshop correction UI (Phase 3)
- Customer approval portal (Phase 3)
- Engraving params assignment (Phase 4)
- Real NAS writes (Phase 2 — agent)
- Multi-user backend (Phase 1 uses localStorage user DB)
- ERP write-back (Graphics Activity, Engraving Details) — Phase 2+
- WebSocket real-time updates — Phase 2 (agent)

──────────────────────────────────────────────────────────────────────────────
16. STARTING PHASE 1
──────────────────────────────────────────────────────────────────────────────

I will:
1. Backup current `dashboard_mockup_v3.html`
2. Rewrite as modular ES6 single-file with:
   - Auth system (login, JWT, role guard, profile)
   - Settings modal (Local/NAS, ERP creds, test connection, **User Management tab for admin**)
   - Intake screen (SO fetch, verify, XML gen, folder create)
   - Folder open buttons (Local file://, NAS UNC)
   - Audit Log viewer
   - User profile modal
   - All existing v3 views preserved
3. Port `verify_sales_order.py` + `build_from_erp.py` logic to TypeScript
4. Embed `rules.json` + `erp_client` logic
5. Test with `KG2627070283` and `KG2627070271`
6. Seed default users: `admin` (role=admin), `intake1`, `artpro1`, `photoshop1`, `qc1`, `cs1`, `engraving1`

**Ready to start.** Confirm or ask for adjustments.