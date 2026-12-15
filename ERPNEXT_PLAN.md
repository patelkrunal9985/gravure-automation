# ERPNext Implementation Plan — Gravure Job Automation

Status: **plan only, nothing built.** Mock: `erpnext_mockup.html`.
Target: `https://krunal.kreativgravures.com/desk`

> This plan supersedes the `dashboard_mockup_v3.html` direction for any screen it
> covers. `AGENTS.md` currently says the v3 dashboard is the product shell; that
> rule needs an explicit decision before build starts.

---

## 1. Scope and boundary

Three layers. The split is the whole design — every shortcut that collapses it
causes a support problem later.

| Layer | Owns | Must never |
|---|---|---|
| **ERPNext** (Oracle VM) | Job record, workflow, approvals, roles, audit, rules, customer comms | Touch a file byte |
| **Worker** (container on the NAS) | Folders, file moves, hashing, AE submission/collection, Navigator drop | Invent a value |
| **Esko AE + ArtPro+** | Normalize, preflight, trap, marks, step & repeat, separations | Be trusted blindly — output is verified |

**Why the worker pulls instead of being called:**

```
worker → HTTPS → ERPNext        (outbound only — always works)
```

No inbound port, no tunnel, no CIFS mount, no CORS. This is what removes the
current `502` and the `192.168.86.x` ↔ `192.168.31.x` subnet problem. The Oracle
VM is further from the NAS than this laptop is, so a push model would need
network work that the pull model does not.

---

## 2. DocTypes

### 2.1 `Gravure Job`

Autoname: `field:so_number`. The Sales Order number **is** the document name,
so the search field and the primary key are the same thing.

**Link fields**

| Field | Type | Notes |
|---|---|---|
| `so_number` | Data | autoname, unique, indexed |
| `sales_order` | Link → Sales Order | not optional |
| `customer` | Link → Customer | fetched, read-only |
| `job_folder` | Data | absolute path returned by the worker |

**Sales order mirror (read-only, `fetch_from`)**
`item_description`, `qty`, `order_date`, `substrate`, `delivery_date`,
`ship_to_customer`

**Cylinder / engraving** — `screen_ruling`, `cell_depth`, `cell_angle`,
`wall_angle`, `cell_shape`, `cylinder_dia`, `copper_thickness`

**Prepress policy** — `trap`, `choke`, `mirror`, `eye_mark`, `resolution`,
`ripo_folder`

**Provenance** — for every field above, a sibling `<field>_src` Select of
`SOURCE` / `DERIVED` / `UNKNOWN`, plus `<field>_rule` Data holding the rule id
when `DERIVED`.

> Rule: `UNKNOWN` on a required field blocks `before_submit` with `frappe.throw`.
> No default. No placeholder. The job exists and is visibly blocked — it does not
> get quietly completed downstream.

### 2.2 `Gravure Job File` (child)

`filename`, `full_path`, `role` (Customer / Kreativ / Artpro Approved / XML),
`size`, `sha256`, `version`, `state` (Received / Converted / Generated / Manual).

Hash is mandatory: it is the only way to prove which file went to the customer.

### 2.3 `Gravure Job Stage` (child)

`stage`, `mode` (Auto / Manual), `owner_role`, `tool`, `tool_version`,
`started`, `finished`, `state`, `log`.

### 2.4 `Gravure Settings` (Single)

NAS root, allowed root name (`KGAUTOMATION`), AE hot folder path, AE ticket name,
Navigator hot folder, worker poll interval, and the values currently living in
`engine/rules.json` — including each rule's `verified` flag. `machine` and
`shopPolicy` are `null`/`verified:false` today; this makes that visible in the UI
instead of buried in JSON.

---

## 3. Workflow

`Frappe Workflow` doctype. Every transition is permission-checked server-side.

| # | State | Owner role | Doc status | Allow edit |
|---|---|---|---|---|
| 1 | Draft | intake | Draft | Yes |
| 2 | Folders Created | worker | Draft | Yes |
| 3 | Files Received | intake | Draft | Yes |
| 4 | Converted | AE | Draft | Yes |
| 5 | Prepress | AE | Draft | No |
| 6 | Internal QC | qc | Draft | No |
| 7 | Awaiting Customer | cs | Draft | No |
| 8 | Approved | cs | Submitted | No |
| 9 | Imposed | AE | Submitted | No |
| 10 | Ready to Engrave | worker | Submitted | No |
| 11 | Delivered | cs | Submitted | No |

**Roles:** `Intake`, `Prepress`, `Imaging`, `QC`, `CS`, `Engraving`, `Supervisor`.
Supervisor can override any transition **with a reason**, which is written to the
audit trail.

This replaces three things the current dashboard fakes: the client-side login,
the `localStorage` audit log, and the `ROLES` array in JavaScript.

---

## 4. Buttons → actions

All buttons enqueue and return immediately. None block the form.

| Button | Enqueues | Who does the work |
|---|---|---|
| Create Folders | folder job | worker |
| Refresh Files | directory listing | worker |
| Convert to PDF | normalize job | AE (ArtPro+) |
| Run Prepress | AE ticket | AE |
| Send for Approval | email + approval record | ERPNext |
| Impose | AE step & repeat | AE, **only after Approved** |
| Submit to Navigator | hot-folder drop | worker |

`Impose` is disabled in the UI until the workflow reaches `Approved`, and the
server re-checks the same condition — the UI guard is a courtesy, not the rule.

---

## 5. Worker contract

The worker is a small service. It needs five operations.

| Operation | Direction | Payload |
|---|---|---|
| `claim` | worker → ERP | next job in a queue state |
| `report_stage` | worker → ERP | stage, state, tool, version, log |
| `report_file` | worker → ERP | filename, role, size, sha256 |
| `listing` | worker → ERP | folder contents (answers `Refresh Files`) |
| `fail` | worker → ERP | error + where it stopped, job moved to exception |

Authentication: an ERPNext API key/secret pair scoped to a `Gravure Worker` role
that can write only `Gravure Job Stage`, `Gravure Job File`, and the job's state.

---

## 6. Esko integration

**Route: hot folder + SmartNames. Start here.**

1. ERPNext owns the per-job values (ruling, depth, trap, choke, mirror, eye mark).
2. Worker writes the job XML — the same `*_master.xml` shape `parse_jobcard.py`
   already produces.
3. Worker drops file + XML into an AE-watched folder.
4. AE ticket reads per-job values through **SmartNames** and runs.
5. AE writes output to a known path; worker hashes it and reports back.

One ticket, many jobs. You are not authoring AE tickets per job.

**Not chosen for phase 1:** AE REST API (needs a version check), Shuttle
(viable alternative if the hot folder proves awkward).

**Navigator:** the plan assumes hot-folder submission, matching the existing
`NAV_SUBMIT → "Submit package to Navigator / RIP hotfolder"` stage in the v3
model. **Unconfirmed** — see open questions.

---

## 7. Folder rule (already built and tested)

```
KG2627070283
  year   = chars 4–5 after "KG"  → 2627
  month  = chars 6–7             → 07 → July
  segment= Sales Order `customer` field, verbatim
  leaf   = SO number

/share/KGAUTOMATION/2627/July/PRINTEN ENTERPRISE/KG2627070283/
    XML / Artpro Approved / Kreativ Files / Customer Files
```

Guards that stay exactly as they are:

- root must be named `KGAUTOMATION` — anything else is refused
- empty customer → **refuse**, never a placeholder
- existing folders are reused, never deleted
- overwrite touches only files this system generated

---

## 8. Phases

### Phase 0 — fix reachability (½ day)
- Confirm the NAS worker can reach the AE hot folder and the Navigator hot folder.
- Confirm worker → ERPNext outbound HTTPS works.
- **Gate:** if the worker cannot reach AE, stop. Nothing downstream matters.

### Phase 1 — DocTypes + workflow (1 week)
- `Gravure Job`, `Gravure Job File`, `Gravure Job Stage`, `Gravure Settings`
- Provenance fields + `before_submit` guard
- Workflow + roles
- **Acceptance:** an `UNKNOWN` field refuses submit; a `SUPERVISOR` override writes
  a reason to the audit trail; no custom JS login or role array remains.

### Phase 2 — worker skeleton (1 week)
- `claim` / `report_stage` / `fail` against one hard-coded stage
- **Acceptance:** pressing `Create Folders` in ERPNext produces a folder on the
  NAS and the stage row fills in — proven twice in a row, second run reuses.

### Phase 3 — convert lane (1 week)
- CDR/AI → PDF/X through AE normalize; hash; move to `Kreativ Files`
- **Acceptance:** one real `.cdr` and one real `.ai` convert and land in the right
  subfolder with a matching hash. Failures land in exception, not silently.

### Phase 4 — prepress ticket (1–2 weeks)
- SmartNames mapping against your actual ticket
- Trap, marks, preflight driven from ERP values
- **Acceptance:** changing `trap` on the job changes the AE output, verifiable by
  re-running one job at two settings.

### Phase 5 — approval + delivery (1 week)
- Proof email, portal link, approval record with timestamp + file hash
- Step & repeat gated on approval
- Navigator submission
- **Acceptance:** an unapproved job cannot reach `Imposed` even by calling the API
  directly.

### Phase 6 — migration + rollout (1 week)
- Staging site, dry-run on historicals, rollback plan
- **Gate:** staged against production-like data before the Oracle VM is touched.

---

## 9. Open questions — blocking

1. **AE version, and does it expose a REST/Web API?** (AE → Help → About)
2. **Where does AE run** — host/IP, and same subnet as the NAS (`192.168.31.x`)?
3. **Which AE ticket** do we reuse, and does it use SmartNames? What are the
   parameter names?
4. **Navigator** — what product is it, and how does it receive a job?
5. **Does ArtPro+ import CDR natively?** Unverified. One real file settles it.
   If not, LibreOffice headless covers that lane only.
6. **Does `AGENTS.md` get amended** so ERPNext is the shell?

Questions 1, 2 and 4 gate Phase 0. 3 and 5 can arrive while Phase 1 is built.

---

## 10. Explicitly not building

- A second dashboard. This replaces `dashboard_v4.html` and the v3 mock for every
  screen it covers.
- A prepress engine. You own AE and ArtPro+; the job is to call them.
- A file browser. Browsers cannot browse a network share — the worker lists and
  the grid displays.
- Click-to-open-folder. Browsers block `file://` from HTTPS. Copy-path is the
  mechanism; a registered `gravure://` handler is an optional 1-hour extra.
- Any default for an `UNKNOWN` field.
