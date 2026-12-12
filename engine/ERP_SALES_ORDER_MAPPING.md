# Sales Order → AE Ticket XML — Field Mapping

Status: **adapter built and verified** against Sales Order `KG2627070283`.
The XML contract is unchanged — same elements, same order as the PDF-derived
`KG2627070276_master.xml`.

Implementation: `engine/erp_client.py` (read-only REST) and
`engine/build_from_erp.py` (Sales Order → `fields` → `build_job()` →
`write_outputs()`).

```
python build_from_erp.py KG2627070283 --dry-run   # inspect only
python build_from_erp.py KG2627070283             # write orders/<JobNo>/
```

Source of truth: **Sales Order** on `krunal.kreativgravures.com` (ERPNext 16.61).
No job card, no PDF parsing in the new flow.

Field names below were verified against the live schema (copilot glossary,
2026-11-29), not guessed. Anything marked **GAP** is not confirmed to exist on
the Sales Order.

---

## 1. Identity and shape

| Fact | Value |
|---|---|
| One Sales Order | one job |
| Job number | `Sales Order.name` (e.g. `KG2627070283`) |
| Cylinder count | `custom_no_of_cylinders` (Int) |
| Colour/cylinder rows | `Color Details` child table on the Sales Order |
| Colour row order | `Color Details.idx` |
| Artwork | `custom_drawing_id_number` → `Drawing Details` |

```
Sales Order
 ├── header fields        (customer, dates, substrate, geometry, layout)
 ├── Color Details[]      (one row per cylinder: color, code, separation, cylinder_no)
 └── Drawing Details       (artwork record, linked)
```

`custom_no_of_cylinders` is a **count**. It is the authoritative `TotalCylinders`,
but the ink sequence comes from the `Color Details` rows, not from the count.
If the count and the row count disagree, that is an intake exception.

---

## 2. Mapping table

`engine/parse_jobcard.py :: build_job(fields, rules)` consumes the `fields` dict.
Map the Sales Order onto that dict; the XML writers stay untouched.

### Header

| `fields` key | XML element | Sales Order source | Status |
|---|---|---|---|
| `OrderNo` | `JobNumber` | `name` | direct |
| `JobName` | `JobName` | `custom_job_name` | direct (fallback: first item `item_name`) |
| `BillingName` | `CustomerName` | `customer_name` | direct |
| `ShipTo` | `ShipToCustomer` | shipping address `address_title` | direct |
| `ShipAddress` | `ShipToAddress` | shipping address, joined lines | direct |
| `OrderDate` | `OrderDate` | `transaction_date` (→ `DD-MM-YYYY`) | format |
| `DeliveryDate` | `DeliveryDate` | `delivery_date` (→ `DD-MM-YYYY`) | format |
| `TotalCyl` | `TotalCylinders` | `custom_no_of_cylinders` | direct |
| `PrintSide` | `PrintSide` | `custom_printing_side` (`Reverse`/`Surface` → upper) | transform |
| `SubstrateRaw` | `Substrate` | `custom_print_on` (+ `custom_print_on_2`) | direct |
| `ProofOn` | `ProofOn` | **no source in ERP** | `UNKNOWN` → blocks |
| `ScreenRuling` | `ScreenRuling` | **no source in ERP** | `UNKNOWN` → blocks |

`OrderType` was hardcoded `NEW`; it is now derived from `custom_fab_roll` /
`custom_sup_roll` / `custom_jobtype` (rule `order_type_v1`):
fab only → `NEW`, sup only → `REPEAT`, both → `MIX`.

### Colours

| `fields` key | XML | Sales Order source |
|---|---|---|
| `Colors[row] = name` | `InkSequence`, `Colors/Color@name` | `custom_color_details.color_name` keyed by `idx` |
| — | `Color@type` | derived from `color_name` / `panton_code` (no separation field exists) |
| — | `Color@ink` | derived by `classify_color()` / `ink_name_for()` |
| — | `Color@cylinder` = `CYLn` | `custom_color_details.cylinder_no` |
| — | `Cylinders/Cylinder@code` | `KG…_CYLn_<abbrev>` (existing rule) |

Live `Color Details` fields are only `color_name` (Data), `panton_code` (Color),
`cylinder_no` (Int). There is no `separation_type` and no `proof_status` — the
copilot glossary is stale on this. Spot/process classification therefore has to
keep coming from `rules.json` colour keywords, or from `panton_code` when set.

### Geometry

| `fields` key | XML element | Sales Order source |
|---|---|---|
| `CylCircum` | `CylinderCircumferenceMM` | `custom_final_height` (**label says "Circum"**) |
| `FinalDia` | `CylinderDiameterMM` | `custom_final_dia` |
| `MSDia` | `MSDiameterMM` | `custom_ms_dia` |
| `CylLength` | `CylinderLengthMM` | `custom_full_width` |
| `EngraveWidth` | `EngraveWidthMM` | `custom_width` |
| `AddWidth` | `AddWidthMM` | `custom_additional_width` |
| `BoreOD` | `BoreODMM` | `custom_bore_od` (ID: `custom_bore_id`, stepped: `custom_st_bore`) |
| `KeywayWidth` | `KeywayWidthMM` | `custom_keyway_width` |
| `KeywayDepth` | `KeywayDepthMM` | `custom_keyway_depth` |
| `KeywayType` | `KeywayType` | `custom_keyway_type` |
| `Degrees` | `KeywayAngleDeg` | `custom_degree` |
| — | `CopperThicknessMM` | **no source in ERP** → blocks |

Derived: if `custom_final_height` is blank, `build_job()` computes
`π × custom_final_dia`, rounded to 0.1.

### Layout

| `fields` key | XML element | Sales Order source |
|---|---|---|
| `DesignWidth` | `DesignWidthMM` | `custom_design_width` |
| `DesignHeight` | `DesignHeightMM` | `custom_design_hight` (**"hight" typo is real**) |
| `LanesAcross` | `LanesAcross` | `custom_repeats` (**this is lanes across, not repeats around**) |
| `RepeatsAround` | `RepeatsAround` | `custom_steps` (**this is repeats around, not `custom_repeats`**) |
| — | `EyeMarkPosition` | hardcoded `TOP_RIGHT`; `custom_eye_mark` (Check) should drive an `EyeMarkRequired` flag |

### Engraving / automation

| XML | Source |
|---|---|
| `Resolution`, `CellAngle`, `CellDepth`, `WallAngle`, `LandWidth` | **machine settings**, not job data — belong to the engraver, not the ticket |
| `QualityMode` | **no source in ERP** → blocks |
| `RIPFolder` | derived from screen ruling — blocked while ruling is `UNKNOWN` |
| `GlobalTrapWidth` | **no source in ERP** → blocks |
| `WhiteChoke` | derived from colours + substrate |
| `MirrorRequired` | derived from print side |
| `WhiteInkRequired`, `WhiteChokeRequired` | derived from colour classification + `whiteSubstrateKeywords` |
| `ColumnColorSequencing` | rule (true) |
| `ProofRequired`, `FirstArticleInspection` | `rules.json` defaults |

`custom_ink_type` (UV / WATER / PU / …) should also feed RIP routing — it is a
real field and arguably a better routing signal than ruling alone. Raise it
before changing `rules.json`.

---

## 2a. Sales Order calculation rules (read from the live Client Script)

The Sales Order calculates its own geometry in `Sales_Order_Single_ClaudeAI`.
These are not opinions — they are the actual shop formulas, and they tell us
which field means what:

```
custom_no_of_cylinders  = custom_fab_roll + custom_sup_roll
custom_final_height     = custom_design_hight × custom_steps      → Circum
custom_material_width   = custom_design_width × custom_repeats    → web width (lanes)
custom_full_width       = material_width + custom_r_width + custom_additional_width
custom_final_dia        = custom_final_height / custom_pie_value
custom_ms_dia           = final_dia − (final_height < 850 ? 0.20 : 0.25)
custom_cylinder_diameter= custom_final_height / custom_pie_value
custom_single_tmm       = final_height × full_width / 1000
custom_cylinder_tmm     = single_tmm × no_of_cylinders
```

Consequences for the XML:

| XML | Source | Why |
|---|---|---|
| `LanesAcross` | `custom_repeats` | material width = design width × repeats |
| `RepeatsAround` | `custom_steps` | circum = design height × steps |
| `CylinderCircumferenceMM` | `custom_final_height` | already the derived circum |
| `CylinderDiameterMM` | `custom_final_dia` | = circum / pie |
| `EngraveWidthMM` | `custom_full_width` | material + R width + additional |
| `TotalCylinders` | `custom_no_of_cylinders` | fab + sup rolls |

The Sales Order **validates** `custom_no_of_cylinders == len(custom_color_details)`
and blocks save when they differ. So the ERP already enforces the same check the
intake queue was going to do — our intake can trust it, and only flag cards saved
before that validation existed.

---

## 2b. Graphics Work is a handle, not the pipeline

`Graphics Work` exists as a submittable doctype named `{sales_order}.G.##`, with
`sales_order`, `job_name`, `graphics_date`, `completion_date`, `remarks` and an
`activity` child table. **Its built-in workflow is not part of this design.**

Decision: **the v3 dashboard owns the stage and pushes it into ERP.** The
Graphics Work record only ties a Sales Order to its dashboard tile. It is not
read back to decide where the job is, and the ERP workflow can stay unused
without blocking the automation.

One source of state. v3 → ERP, never the reverse.

---

## 3. Open gaps (block a clean 1:1 map)

1. **Screen ruling** — no field in ERP anywhere. `Engraving Details` has
   `angel` (screen angle) and `stylus` (130/120/110/100), not ruling. Status:
   `UNKNOWN`, blocks.
2. **Proof substrate (`ProofOn`)** — `Proofing Details` only has `date` and
   `remarks`. Status: `UNKNOWN`, blocks.
3. ~~Print lanes~~ — resolved: `LanesAcross = custom_repeats`,
   `RepeatsAround = custom_steps`.
4. ~~Repeat vs new~~ — resolved: derived from fab/sup rolls.
5. **Eye mark** — `custom_eye_mark` (Check) exists; the position does not.
   Status: `UNKNOWN`, blocks.
6. **Separation type** — no field; classify from colour name / panton code.
7. **Copper thickness, trap width, quality mode** — no field anywhere.
   Status: `UNKNOWN`, blocks.

`Engraving Details` (`date`, `color`, `stylus`, `angel`, `shadow`, `highlight`,
`channel`, `machine`, `remarks`) is unused today. Stylus and screen angle are
real AE inputs, but they are recorded per engraving run, not per job, so they
are not a job-ticket source.

**None of these is filled by a default.** Each one blocks the ticket until a
real source exists (ERP field, drawn rule, or recorded operator decision).

---

## 4. What the current "Create Graphics Work" button really does

It is a Client Script (`Sales_Order_Single_ClaudeAI`, enabled) on the Sales Order
form. Verbatim behaviour:

```js
frappe.call get_list Graphics Work where sales_order = frm.doc.name
if any:  msgprint "Graphics work already created."  -> open that record
else:    new Graphics Work doc, set sales_order = frm.doc.name -> open the form
```

So today the button:

- creates **nothing** on the server — it opens an unsaved `Graphics Work` form,
- uses one-graphics-work-per-sales-order,
- relies on the user to fill `job_name`, `graphics_date`, `remarks`, `activity`,
- has no AE interaction at all.

That is the temporary shape we mimic. The replacement button should:

1. keep the same guard (one Graphics Work per Sales Order),
2. still create the `Graphics Work` record (the ERP-side job handle),
3. add the missing step: build the XML and hand it to AE,
4. report back `jobNo`, XML path, AE path and warnings,
5. write the audit entry.

Both the ERP button and the dashboard button call one **on-prem graphics agent**,
because the ERP is hosted and AE is local. The agent builds the XML, writes
`orders/<JobNo>/`, and publishes to the AE intake folder atomically (temp →
rename).

Sequencing stays: **no AE job until the operator confirms.** The intake inbox is
pre-AE staging.

---

## 5. Verification plan (once one real Sales Order is readable)

1. Fetch `KG2627070283` with child tables (`Color Details`) and the shipping address.
2. Map → `fields` → `build_job()` → `write_outputs()`.
3. Diff against an existing PDF-derived master XML for the same shape
   (`KG2627070276` is the clean 4-colour reference).
4. Assert: cylinder count == `Color Details` rows == `Colors@count`.
5. Then wire the button and the AE handoff.

---

## 6. No silent defaults — provenance model

Decision: **nothing is defaulted.** Every value in the ticket is one of three
states, and the state travels with the value.

| State | Meaning | May the ticket be sent? |
|---|---|---|
| `SOURCE` | a field on the Sales Order / child table | yes |
| `DERIVED` | computed by a rule from `SOURCE` values | yes, if the rule is deterministic |
| `UNRESOLVED` | no ERP value and no rule | **no** — blocks, or goes to intake review |

The failure mode this avoids: an empty element is not "derived later". AE either
rejects the job or silently applies its own value, and nobody can tell which
rule produced the cylinder. Explicit `UNRESOLVED` is always better than silence.

### 6.1 Classification of the current ticket

| Class | Elements |
|---|---|
| `SOURCE` | JobNumber, JobName, CustomerName, ShipToCustomer, ShipToAddress, OrderDate, DeliveryDate, PrintSide, Substrate, InkSequence, Color names, all CylinderGeometry values, DesignWidth/Height, LanesAcross, RepeatsAround |
| `DERIVED` | OrderType (fab/sup rolls + job type), TotalCylinders (row count), Color.type, Color.ink, Cylinder.code, MirrorRequired (print side), WhiteInkRequired / WhiteChokeRequired / WhiteChoke (colours + substrate), RIPFolder (ruling) |
| `UNRESOLVED` | **ScreenRuling**, **ProofOn**, **EyeMarkPosition** (only a checkbox exists), **CopperThicknessMM**, **GlobalTrapWidth**, **QualityMode**, **ProofRequired**, **FirstArticleInspection**, **ColumnColorSequencing** |
| `MACHINE` | Resolution, CellAngle, CellDepth, WallAngle, LandWidth — these are engraving-machine settings, not job data |

`MACHINE` is the important discovery: five values currently in the ticket are
properties of the machine, identical for every job. They do not belong in a
per-job ticket at all. Either AE holds them per machine, or one shared config
supplies them — but they are not "defaults for missing job data".

### 6.2 Silent assumptions in the engine today

`build_job()` / the XML writers currently fall back without telling anyone:

| Fallback | Value | Visible in output? |
|---|---|---|
| print side | `REVERSE` | no |
| substrate | `UNKNOWN` | no |
| screen ruling | `60` | warning only |
| lanes / repeats | `1` | no |
| copper thickness | `0.35` | no |
| eye mark position | `TOP_RIGHT` | no |
| proof required / first article / column sequencing | `true` | no |
| white choke | `0.20` | no |

Under the new policy these become `UNRESOLVED` and block the send, or are
explicitly recorded as an operator decision on intake.

### 6.3 Proposed ticket shape

Keep the existing elements so AE mapping does not change; add the state:

```xml
<ScreenRuling status="UNRESOLVED"/>
<EyeMarkPosition status="UNRESOLVED" required="true"/>
<CopperThicknessMM status="UNRESOLVED"/>
```

and one summary block the intake can render:

```xml
<Intake>
  <Source>Sales Order KG2627070283</Source>
  <Unresolved>ScreenRuling,ProofOn,EyeMarkPosition</Unresolved>
  <ResolvedBy>operator@kreativ</ResolvedBy>   <!-- when filled on intake -->
</Intake>
```

`UNRESOLVED` is a **send blocker**, not a warning. The dashboard stage cannot
advance past intake while one exists.

### 6.4 Where derivation runs

Not in AE. AE has no access to `rules.json`, and two rule engines that disagree
is worse than none. Derivation runs in one place - the build step - and its
result is written into the ticket with `status="DERIVED"` plus the rule id.

