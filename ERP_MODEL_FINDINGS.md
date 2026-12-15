# Findings before any change

Read-only survey of `krunal.kreativgravures.com` on 2026-12-14.
**No object on the server was created, modified or deleted.**

Credentials: `graphics.api@kreativgravures.com`, now holds System Manager.

---

## 1. Platform

| Item | Value |
|---|---|
| Frappe | 16.62.2 (`version-16`) |
| ERPNext | 16.62.0 (`version-16`) |
| Installed apps | `gravures_custom` 0.0.1, `india_compliance`, `print_designer`, `kreativ_notification`, `scan_app`, `insights`, `offsite_backups` |
| Custom module | `Gravures Custom` — 8 DocTypes |

My earlier plan targeted **v14–v15**. It is **v16** — DocType JSON and any
framework calls must be written for v16.

---

## 2. The existing gravure model

### `Sales Order` is the live job record

- **3,775** records. Distribution: `Ready for Billing` 3,358 · `Open` 186 ·
  `Hold` 148 · `Fabrication In Process` 51 · `Engraving in Process` 13 ·
  `Proofing In Progress` 13 · `Fabrication Complete` 5 · `Canceled` 1.
- **Active workflow `Sales order`**, field `workflow_state`:
  `Open → Fabrication In Process → Fabrication Complete → Engraving in Process → Proofing In Progress → Ready for Billing`, plus `Hold` and `Canceled`.
- **122 custom fields**, of which the prepress ones are already real:
  `custom_job_name`, `custom_jobtype`, `custom_no_of_cylinders`,
  `custom_cylinder_diameter`, `custom_design_width`, `custom_design_hight`,
  `custom_full_width`, `custom_material_width`, `custom_repeats`,
  `custom_steps`, `custom_pie_value`, `custom_degree`,
  `custom_printing_side`, `custom_print_on`, `custom_ink_type`,
  `custom_web_direction`, `custom_eye_mark`, `custom_tracker_line`,
  `custom_slitting_mark`, `custom_sr_mark`, `custom_artwork_approved`,
  `custom_artwork_received_as`, `custom_urgency`,
  `custom_color_details` (cylinder ↔ colour = the separation map),
  `custom_engraving_details`, `custom_graphics_details`,
  `custom_proofing_details`.
- **109 Property Setters** and **9 Client Scripts** already customise the form
  (2 active: `Sales_Order_Single_ClaudeAI`, `SalesOrderListCustomization`).
- The line item is simply **`Engraving Cylinder`** — the SO is a billing
  document for cylinders, not a description of the print job. The print job
  lives in `custom_job_name` / `custom_jobtype`.

### `Graphics Work` is the existing artwork tracker — and it is abandoned

- Autoname `{sales_order}.G.##`, linked to `Sales Order`, `track_changes=1`.
- Child `Graphics Activity` whose activity options are exactly the prepress
  steps: `ARTWORK APPROVED`, `PS CLEAR`, `LINE WORK`, `PHOTOSHOP`, `ART PRO`,
  `CORRECTION PARTY`, `CORRECTION OUR`, `OTHER WORK`, `JOB CHECKING`,
  `COREL N ILLUSTRATOR`, `ARTWORK SEND TO CUSTOMER FOR APPORVAL`.
- **Active workflow `Graphics`** with 16 states including
  `File Received → Art Pro → Waiting Customer Approval → Photoshop → PS Clear → Job Checking → Completed`,
  and the change-request loop back to `Coral / Illustrator` / `Photoshop` / `Art Pro`.
- **Only 8 records ever.** 7 are `KGDev…` test rows from 2024-10. The only
  real one, `KG2526030118G01`, was created 2026-03-21, has zero activity rows,
  and is still `Open`. `anil@kreativgravures.com` last touched it.
- Every state transition is `allowed=Graphics User` — no role separation.

**This is the customer-approval workflow I proposed building from scratch. It
already exists, was built for exactly this, and is not in use.**

### `Job Card` is the engraving execution layer

3,965 records, tied to Work Orders (`W-KG2526020114-1`). Separate concern; not
touched by this design.

---

## 3. My previous mock was wrong on the data

I stated values in `erpnext_mockup.html` that are not in the database. Correcting
them here, with the real record for `KG2627070283`:

| Mock said | Reality | Verdict |
|---|---|---|
| Job `TAJ ATTA 5KG` | `DAF BESAN 30KG` | **fabricated** — `TAJ ATTA 5KG` is a different order, `KG2627070276` |
| Substrate `LDPE-White` | `custom_print_on` = `BOPP` | **fabricated** — no substrate field exists |
| Qty `120,000 m` | item `Engraving Cylinder`, `2 Nos`, ₹23,985.50 | **fabricated** |
| State `Internal QC` | `Proofing In Progress` | **fabricated** |
| `60 LPI / 35 µm / 45° / 130° / Quadrangular / 146.42 mm` shown as `DERIVED maching.*` | `rules.json` `machine` is `null`. No ruling, depth, angle or wall-angle field exists anywhere. Cylinder dia is real: **283.3 mm** | **fabricated** |
| 21 UNKNOWN parameters | a smaller, different set — see §4 | **wrong count** |
| Folder `2627 / July / PRINTEN ENTERPRISE / KG2627070283` | consistent: `transaction_date` 2026-07-28, FY 26-27 | **holds** |

Real values for `KG2627070283`: 2 cylinders · Ø283.3 · design 620 × 890 ·
full width 700 · material width 620 · repeats 1 · steps 1 · pie 3.1416 ·
degree 18 · `Reverse` · `BOPP` · `Regular` · delivery 2026-08-04 ·
cyl 1 = `SP`, cyl 2 = `SP BG`.

---

## 4. What is genuinely missing on that job

Present and usable: everything in §3.

Actually blank / zero:

| Field | Value | Problem |
|---|---|---|
| `custom_ink_type` | `''` | unknown |
| `custom_web_direction` | `''` | unknown |
| `custom_artwork_approved` | `None` | unknown |
| `custom_artwork_received_as` | `''` | unknown |
| `custom_eye_mark` | `0` | **ambiguous** — "no eye mark" or "not recorded"? |
| `custom_tracker_line` | `0` | ambiguous |
| `custom_slitting_mark` | `0` | ambiguous |
| `custom_sr_mark` | `0` | ambiguous |

The four Check fields are the important one. A `Check` that was never ticked is
indistinguishable from a deliberate "no". Under the no-guessing rule I cannot
treat `0` as either answer, so **I am not building on these until you tell me
what `0` means.**

---

## 5. Constraints discovered

1. **One workflow per DocType.** Frappe drives a single `workflow_state` field.
   `Sales Order` already uses it for production (`Fabrication → Engraving →
   Proofing → Billing`). Prepress runs *before* fabrication, so it cannot be
   layered into that same field without rewriting the live production workflow
   that 3,775 orders are sitting in.

2. **`Server Script` is `403`** even with System Manager, via API. So I cannot
   add server-side Python over REST. DocTypes created over the API are *custom*
   DocTypes with **no controller** — meaning no `before_submit` guard.

3. **Field-level permissions exist.** `Sales Order.custom_artwork_approved`
   returns `PermissionError: You do not have permission to access field` for this
   API user, at a higher permlevel. Any worker reading it needs permission
   granted deliberately — not worked around.

4. **`gravures_custom` is deployed**, so the org has a bench + deploy path. The
   guard belongs in app code there, not in a REST workaround.

---

## 6. Recommended design — additive only

Because of constraint 1, prepress needs **its own DocType with its own
workflow**. Because of the duplication risk that killed the old dashboard, that
DocType must **reference** the Sales Order, never copy from it.

```
Sales Order  (KG2627070283)          ← untouched. Owns production workflow + master data.
      │  1:1 link, values fetched read-only
      ▼
Gravure Job  (KG2627070283)          ← NEW. Owns the prepress workflow, folder, files, stages.
      ├── Gravure Param   (child)    ← provenance: parameter → SOURCE/DERIVED/UNKNOWN + rule id
      ├── Gravure File    (child)    ← filename, role, size, sha256
      └── Gravure Stage   (child)    ← stage, AUTO/MANUAL, owner, tool, state, log
Gravure Settings (Single)            ← NAS root, AE hot folder/ticket, Navigator, rules_verified
```

**Why this and not the alternatives**

| Option | Verdict |
|---|---|
| **A. New `Gravure Job`, values fetched from SO** | **Recommended.** Own workflow, no duplication, no change to the live production workflow or its 3,775 orders. |
| B. Extend `Sales Order` directly | Rejected: needs a second workflow on a DocType that already has one, and would mean editing the production workflow in place. |
| C. Revive `Graphics Work` | Rejected for now: its workflow is one-role (`Graphics User`), it has none of the prepress parameters, and reviving it still leaves the operator opening two documents. Its **activity list and approval loop are worth reusing as vocabulary** — I would copy the state names, not the doctype. |

### Objects created (all new — nothing existing modified)

| # | Object | Type |
|---|---|---|
| 1 | `Gravure Job` | DocType, `autoname = field:so_number` |
| 2 | `Gravure Param` | child DocType |
| 3 | `Gravure File` | child DocType |
| 4 | `Gravure Stage` | child DocType |
| 5 | `Gravure Settings` | Single DocType |
| 6 | `Gravure Prepress` | Workflow on `Gravure Job` |
| 7 | `Gravure Intake / Prepress / Imaging / QC / CS / Engraving / Worker / Viewer` | 8 Roles |
| 8 | `Gravure Job Buttons` | Client Script |

### Existing objects modified

**None.** No custom field on `Sales Order`, no property setter, no change to
`Graphics Work`, `Job Card`, the `Sales order` workflow, or the 109 existing
property setters.

The only optional touch on an existing object is **one read-only link field on
`Sales Order`** so an operator on the SO can jump to its Gravure Job. I will not
add it unless you ask — the link works in the other direction without it.

### Honest gap

Objects 1–8 created over the API are *custom* DocTypes with **no Python
controller**, so the "no unverified value" guard cannot be enforced server-side
that way. Two ways forward, and I need your call:

- **Deploy the guard into `gravures_custom`** (a `Gravure Job` controller with
  `before_submit`) using your existing bench deploy. Proper, permanent, needs
  whoever deploys that app.
- **Workflow transition conditions** — evaluated server-side by Frappe, settable
  over the API. Blocks transitions, but expresses less and is harder to audit.

---

## 7. Decisions I need

1. **Structure:** confirm `Gravure Job` as a separate 1:1 record (recommended),
   or tell me to extend `Sales Order` in place.
2. **`Check` fields:** does `custom_eye_mark = 0` mean *"no eye mark required"*
   or *"not recorded yet"*? This decides whether 0 blocks the job.
3. **Guard placement:** can someone deploy Python into `gravures_custom`, or do
   I stay API-only?
4. **`Graphics Work`:** leave it abandoned, or is it meant to be revived?
5. **`custom_artwork_approved` is permission-restricted.** Who should be able to
   read it — the `Gravure Worker` role, or nobody?
