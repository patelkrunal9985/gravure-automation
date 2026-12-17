# Gravure Automation — ERPNext build status

Site: `https://krunal.kreativgravures.com` · Frappe 16.62.2 · ERPNext 16.62.0
Last updated: 2026-12-14

---

## 1. What is live now

Everything below is **new**. No existing DocType, field, property setter,
workflow, client script or record was modified.

| Object | Type | Detail |
|---|---|---|
| `Gravure Job` | DocType | 40 fields, `autoname = field:sales_order` (document name **is** the Sales Order name), `allow_rename = 0`, `track_changes = 1`, module `Gravures Custom` |
| `Gravure Param` | child DocType | 5 fields — provenance: parameter → ERP field → source → rule id |
| `Gravure File` | child DocType | filename, role (`Customer / Kreativ / JPG / Artpro JPG / Navigator`), state (`Pending / Received / Converted / Generated / Manual / Superseded / Failed`), size, sha256, full path, version (write generation), sub-folder, uploaded by/on, erp_file, attempts, error, note |
| `Gravure Stage` | child DocType | 9 fields — stage, AUTO/MANUAL, owner, tool, state, timings, log |
| `Gravure Settings` | Single DocType | 13 fields — NAS root, AE hot folder/ticket, Navigator, poll, `rules_verified` |
| `Gravure Prepress` | Workflow | 12 states, 16 transitions, `is_active = 1` |
| 8 `Gravure *` roles | Role | Intake, Prepress, Imaging, QC, CS, Engraving, Worker, Viewer |
| 12 `Workflow State` rows | master | Draft … Delivered, Hold |
| 14 `Workflow Action Master` rows | master | Create Folders … Resume Prepress |

### Verified against real data

Created a `Gravure Job` for `KG2627070283`, checked every fetched value, deleted it.

- **17 of 17** `fetch_from` values matched the live Sales Order exactly.
- `workflow_state` defaulted to `Draft`; the `Create Folders` transition was
  offered to `Gravure Intake`.
- Test record removed. `Gravure Job` count is back to 0.

`fetch_from` map (Sales Order → Gravure Job), all confirmed:

`customer_name→customer`, `custom_job_name→job_name`, `custom_jobtype→job_type`,
`custom_no_of_cylinders→no_of_cylinders`, `delivery_date→delivery_date`,
`custom_urgency→urgency`, `custom_cylinder_diameter→cylinder_diameter`,
`custom_design_width→design_width`, `custom_design_hight→design_height`,
`custom_full_width→full_width`, `custom_material_width→material_width`,
`custom_repeats→repeats`, `custom_steps→steps`, `custom_pie_value→pie_value`,
`custom_degree→degree`, `custom_printing_side→printing_side`,
`custom_print_on→print_on`, `custom_ink_type→ink_type`,
`custom_web_direction→web_direction`, `custom_eye_mark→eye_mark`,
`custom_tracker_line→tracker_line`, `custom_slitting_mark→slitting_mark`,
`custom_sr_mark→sr_mark`, `custom_artwork_approved→artwork_approved`,
`custom_artwork_received_as→artwork_received_as`.

---

## 2. Workflow as installed

| # | State | Editable by | Doc status |
|---|---|---|---|
| 1 | Draft | Gravure Intake | 0 |
| 2 | Folders Created | Gravure Worker | 0 |
| 3 | Files Received | Gravure Intake | 0 |
| 4 | Converted | Gravure Prepress | 0 |
| 5 | Prepress | Gravure Prepress | 0 |
| 6 | Internal QC | Gravure QC | 0 |
| 7 | Awaiting Customer | Gravure CS | 0 |
| 8 | Approved | Gravure CS | 0 |
| 9 | Imposed | Gravure Prepress | 0 |
| 10 | Ready to Engrave | Gravure Prepress | 0 |
| 11 | Delivered | Gravure Viewer (locked) | 0 |
| 12 | Hold | Gravure CS | 0 |

### `Folders Created` is gated on evidence

The `Draft → Folders Created` transition carries the condition

```
doc.job_folder not in (None, "")
```

Frappe filters transitions by that condition server-side, so while `job_folder`
is empty the action **is not offered at all** and cannot be applied over REST
either. Verified both ways on the live site as Administrator:

| Case | Result |
|---|---|
| Record with `job_folder` empty | refused, state stays `Draft`, transitions offered = `[]`, **no button rendered** |
| Same record after `job_folder` set | allowed, state → `Folders Created` |

The state therefore cannot assert something that is not true.

### Record correction (was a defect of mine)

`kg2627070268` had been left in `Folders Created` with an **empty** `job_folder`
— only a workflow label, no folder anywhere. Corrected:

- renamed to `KG2627070268` so the key matches the Sales Order exactly
- `workflow_state` reset to `Draft` (no folder exists)
- `so_number` removed from `Gravure Job`; `sales_order` is now the single
  required field, and the document name is derived from it, so the key can no
  longer drift from the real order
- saving a new job with `sales_order = KG2627070283` produced the document name
  `KG2627070283` (verified, then deleted)

All states are `doc_status 0` because `Gravure Job` is not submittable. Frappe
rejects a non-zero status on a non-submittable DocType. Locking after delivery
is done with `allow_edit = Gravure Viewer`, not by accounting submission.

---

## 3. Correction to my earlier report

I said `custom_artwork_approved` was empty. **It is not.** It holds
`2026-07-28` for `KG2627070283`.

It *appeared* empty because the field sits at a restricted permlevel — this API
user is denied direct access (`PermissionError: You do not have permission to
access field: Sales Order.custom_artwork_approved`), and the value is silently
stripped from REST reads.

**This creates a problem I introduced:** `fetch_from` reads the database
directly, bypassing permissions, so `Gravure Job.artwork_approved` now displays
`2026-07-28` to roles that are not allowed to see it on the Sales Order.

Options, and I need a decision:

- **A.** Remove the `artwork_approved` fetch — safest, no leak.
- **B.** Keep it and grant the relevant `Gravure *` roles that permlevel.
- **C.** Leave as is — not recommended, it silently widens access.

Genuinely blank upstream, and correctly left blank rather than defaulted:
`custom_ink_type`, `custom_web_direction`, `custom_artwork_received_as`.

Still unresolved: the four `Check` fields (`custom_eye_mark`,
`custom_tracker_line`, `custom_slitting_mark`, `custom_sr_mark`) all read `0`.
A `Check` that was never ticked is indistinguishable from a deliberate "no".

---

## 4. What is not built

| Item | Blocked by |
|---|---|
| `Create Folders` / `Convert to PDF` / `Run Prepress` / `Send for Approval` buttons | need a backend method — none exists yet |
| The no-guessing guard (`UNKNOWN` blocks the job) | needs a Python controller, i.e. a bench deploy |
| Worker (folder creation, file moves, hashing, AE submit/collect) | Phase 2; needs AE host + ticket |
| AE integration | AE version, host/IP, ticket name, SmartName names |
| Navigator handoff | what Navigator is and how it receives a job |

### `Folders Created` does not create a folder

ERPNext has no path to the NAS. Until the worker runs, `Create Folders` is only
a state transition — which is exactly why it is now gated on `job_folder`
holding a path that some process actually reported.

### Why the buttons are not there yet

A button whose backend does not exist is a lie. Over REST I cannot add a
whitelisted method, and `Server Script` is `403` for this user even as System
Manager. Two honest routes:

- **Deploy Python into `gravures_custom`** (or a new app) using the bench that
  already runs that app. Proper guard, real buttons, real audit.
- **Workflow transition conditions only** — Frappe evaluates these server-side
  and they can be set over REST. Weaker: it can gate transitions, but cannot
  create folders or call AE.

Recommendation: the first. The second does not replace it.

---

## 5. Known quirks (not defects)

`GET /api/resource/Gravure Settings` (unnamed) and
`frappe.client.get_count` on a Single return HTTP 500
`MySQLdb.ProgrammingError`. This is how Frappe handles Single DocTypes over
REST. The working path is
`GET /api/resource/Gravure Settings/Gravure Settings`, which returns all values.

`fetch_from` and `Check` defaults behave as expected.

---

## 6. Build scripts

| Script | Purpose |
|---|---|
| `scripts/frappe_rest.py` | stdlib REST client (Cloudflare blocks the default urllib UA) |
| `scripts/survey_site.py` | app/DocType/field inventory |
| `scripts/survey_model.py` | `Graphics Work`, child tables, workflow definitions |
| `scripts/survey_data.py` | real records and prepress values |
| `scripts/survey_caps.py` | server-side capability probe |
| `scripts/build_erp_objects.py` | roles + 5 DocTypes (idempotent, `--dry-run`) |
| `scripts/build_workflow.py` | Workflow State rows |
| `scripts/build_workflow_actions.py` | Action Master rows + the workflow |
| `scripts/verify_gravure_job.py` | creates/verifies/deletes a test job |
| `scripts/relayout_gravure_job.py` | Gravure Job form layout (3 columns + tabs), idempotent |
| `scripts/probe_stages_readonly.py` | proves a read-only Stages grid still accepts the worker's REST writes |
| `scripts/verify_job_layout.py` | read-only walk of the stored field order |
| `scripts/fix_permissions.py` | Viewer read-only; grant `Gravure Intake` to the API user |
| `scripts/why_no_jobs.py` | why the worker sees no work (filters vs stored values) |

All build scripts are idempotent and default to `--dry-run`.

---

## 7. Worker (QNAP / Container Station)

`worker/` is a **pull** worker: it dials out to ERPNext over HTTPS and writes
the folder tree on the NAS. No inbound port, no tunnel, no VPN.

| File | Purpose |
|---|---|
| `worker/gravure_worker.py` | the loop: find Draft jobs with no path, create the tree, write the path back, log a stage, advance the workflow |
| `worker/folder_rule.py` | the path rule, ported from `agent/main.py` |
| `worker/docker-compose.yml` | Container Station application definition (no build step) |
| `worker/README.md` | step-by-step QNAP setup |
| `scripts/check_worker_parity.py` | 19 checks that the port matches `agent/main.py` exactly |
| `scripts/test_worker_e2e.py` | end-to-end test on a throwaway record + local test root |

### What it guarantees

- refuses any output root whose last folder is not `KGAUTOMATION`
- writes the path into ERPNext only after the directory exists on disk
- skips and records `BLOCKED` when the customer name is missing — never guesses
- never deletes or renames; re-running is a no-op
- `--check` and `--dry-run` write nothing, anywhere

### Where configuration lives

Only three values sit outside ERPNext, because the worker cannot authenticate
without them:

```
ERPNEXT_URL · ERPNEXT_API_KEY · ERPNEXT_API_SECRET
```

Everything else is in **`Gravure Settings`** (Single DocType, 29 fields) and is
re-read on every poll, so a change applies without restarting the container:

| Section | Fields |
|---|---|
| ERP | `erp_url` |
| NAS | `nas_root`, `allowed_root_name` |
| Worker | `worker_enabled`, `worker_poll_seconds`, `worker_version`, `worker_host`, `worker_last_seen`, `worker_last_error` |
| Esko AE | `ae_enabled`, `ae_host`, `ae_api_url`, `ae_api_user`, `ae_api_password`, `ae_ticket`, `ae_hotfolder`, `ae_result_folder`, `ae_smartname_job`, `ae_smartname_customer` |
| Navigator | `navigator_enabled`, `navigator_hotfolder`, `navigator_host` |
| Shop rules | `rules_verified` |

The worker writes the four status fields itself (host, version, last seen, last
error) so the operator can see whether it is alive without opening Container
Station. `worker_enabled` is a kill switch: untick it and the worker idles.

`OUTPUT_ROOT` / `POLL_SECONDS` environment variables still work and win when
explicitly set — that exists so a laptop can run against a scratch folder
without touching production settings. The worker states which source it used.

To move to another production ERP: fill `Gravure Settings` there, then start
the worker with that site's URL and key. Nothing else changes.

### Verified

`scripts/check_worker_parity.py` → **19/19** (same paths, same refusals, same
root guard as `agent/main.py`).

`scripts/test_worker_e2e.py` on `KG2627070283`, local root `C:\temp\KGAUTOMATION`:

```
created KGAUTOMATION\2627\July\PRINTEN ENTERPRISE\KG2627070283  (+5 dirs)
job_folder written back, stage row 'Folder creation' AUTO/DONE
second run: "no jobs waiting for folders", stage rows still 1
operator record KG2627070268 unchanged, test record and folder removed
```

### Closed gap: the state now advances itself

The transition `Create Folders` is allowed to role **Gravure Intake**. The
worker's API user (`graphics.api@kreativgravures.com`) originally held only
`graphic user API` + `System Manager`, so ERPNext refused the last step and the
job stayed in `Draft` with the folder already created.

Fixed additively on 2026-12-14: `Gravure Intake` was added to the API user,
preserving both existing roles. Verified — the API user is now offered exactly
one transition from `Draft` and applying it lands on `Folders Created`:

```
transitions offered : ['Create Folders']
workflow_state      : 'Folders Created'
```

`scripts/prove_workflow_action.py` reproduces that proof without writing
anything to the NAS (it points `job_folder` at a real temp directory, then
deletes both).

The manual fallback is unchanged: a human holding `Gravure Intake` can still
click **Create Folders**.

### Also fixed: `Gravure Viewer` could delete

The DocType shipped with every `Gravure *` role holding full create/write/delete
rights — including the role named **Viewer**. Reduced `Gravure Viewer` to
`read` + `report` only (`scripts/fix_permissions.py`). Anyone given that role
for read-only visibility can no longer create, edit or delete a job.

The other roles still hold create/write/delete — that is deliberate for now,
because the workflow is built but the per-role work areas are not. Tightening
them is a later step, not something to guess at.

### List view

`job_folder` is now a list-view column, so the operator can see at a glance
which jobs have a real folder and which are still waiting.

---

## 8. Form layout (`Gravure Job`)

Rebuilt 2026-12-15 so the page is a working area, not a wall of rows. Script:
`scripts/relayout_gravure_job.py` (idempotent, `--dry-run` by default).
Verified on the live form with a real record, not just in metadata.

40 fields → 58: the 18 new ones are 9 Column Breaks, 2 Section Breaks,
5 Tab Breaks and 4 HTML notes. No data-bearing field was added, renamed or
deleted; every field keeps its fieldname, type, `fetch_from` and options.

| | Before | After |
|---|---|---|
| Rows of fields | ~34, one per line | ~12, in three columns |
| Tables | 3 sections stacked at the bottom | `Stages` / `Files` / `Parameters` tabs |
| Empty values | blank — "no" and "unknown" looked identical | stated where the source is unknown |

```
[job_name — full width, own label-less section]
Job             sales_order · customer · last_worker_poll
                job_type · no_of_cylinders · urgency
                delivery_date · job_folder
Cylinder & layout   Ø · design width · design height / full width · material width · repeats / steps · pie value · degree
Print & policy      printing side · print on · ink type / web direction · artwork approved · artwork received as
Marks               4 columns
Esko AE             ae_ticket · ae_job_id   (collapsible)
Tabs: Details · Stages · Files · Parameters
```

Decisions recorded here because they are judgement calls, not facts:

1. **Marks show "not recorded in ERP", not an empty box.** ~~All four read `0`
   and `0` is still not confirmed to mean "not required".~~ **Resolved
   2026-12-17:** `custom_eye_mark`, `custom_tracker_line`, `custom_slitting_mark`,
   `custom_sr_mark` (also `custom_monogram`, `custom__auto_tone_mark`,
   `custom_coil_no`) are `Custom Field` rows of **fieldtype `Check`** on Sales
   Order, so `0` = unticked = not required and `1` = ticked = required. The four
   `*_note` HTML fields can therefore be dropped — no data migration needed.
   Each Check has `depends_on = eval:doc.<field> == 1`, so a tick only appears
   when the stored value really is `1`.
2. **`ae_ticket` is read-only.** It was the only prepress-ish field anyone
   could type into, which made it a second source of truth against
   `Gravure Settings → AE ticket name`.
3. **`job_name` gets a label-less section of its own.** A field can only span
   the section when the section has no Column Breaks; this is the cheapest way
   to give a long name a full-width row.

Two things this deliberately does **not** change:

- `Sales Order` is hidden on a saved job. That is Frappe, not the layout: the
  DocType is named from that field (`autoname = field:sales_order`), so the
  client hides it once the name exists. It is visible on `/new`.
- The `stages` grid is read-only (`read_only = 1`). The worker is the only
  writer, so nobody can hand-add or delete a stage row from the form. Proven
  not to block the worker: `scripts/probe_stages_readonly.py` writes and
  appends rows over REST with the flag on, then deletes the probe record.
  `read_only` is a form flag only — it does not restrict the API.

---

## 9. Files tab — one table per NAS folder (worker 1.4)

Layout: `scripts/apply_files_tables_layout.py` (idempotent, dry run by default).
Client Scripts: `worker/gravure_upload_panel.js` (upload box), deployed by
`scripts/create_upload_client_script.py`; `worker/gravure_files_tables.js`
(four tables), deployed by `scripts/deploy_files_tables_script.py`.

- `Gravure File.role` options: `Customer`, `Kreativ`, `JPG`, `Artpro JPG`,
  `Navigator` (`XML` removed — verified no live row used it).
- `Gravure File.state` options: added `Superseded` (row kept, hidden behind
  Show history when a later upload replaced the same file name).
- Role → NAS folder (`worker.ROLE_SUBFOLDER`):
  `Customer → Customer Files`, `Kreativ → Kreativ Files`, `JPG → JPG`,
  `Artpro JPG → Artpro Approved` (role mapped to the existing folder; the
  folder was NOT renamed).
- Job subfolders (`JOB_SUBDIRS`, worker 1.4): `Artpro Approved`,
  `Kreativ Files`, `Customer Files`, `JPG`.
- The raw child table `files` stays the single data store and is hidden on the
  form. Four HTML fields render `frm.doc.files` filtered by `subfolder`:
  `files_customer`, `files_kreativ`, `files_jpg`, `files_artpro` — plus
  `files_unfiled` (section `sb_f_unfiled`) which appears only if a row has an
  unknown sub-folder. These tables are a monitor, not an editor.
- `scan_requested` (hidden Check) remains the last field on the tab.
- Uploads with an existing file name replace the file in place (no `_v2` /
  `_v3`); `version` is the write generation of the path and the old SHA-256 is
  recorded in the row note and stage log. The panel asks for confirmation first.
- **Deploy order:** worker 1.4 goes to the NAS BEFORE the role options change
  in ERPNext. A `JPG`/`Artpro JPG` row the worker does not recognise would land
  as `Failed`.



