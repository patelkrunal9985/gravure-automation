# Project Rules

## UI / UX — v3 is the product shell

- All dashboard/UI work targets `dashboard_mockup_v3.html` unless explicitly told otherwise.
- Every screen must work as **both**:
  1. **Dashboard monitor** — live, at-a-glance status per stage and per role.
  2. **Operator working area** — the place where the operator actually does the work: review, edit, validate, resolve, push forward.
- Build new stages/features as views **inside the v3 shell** (sidebar, header, role selector, stage monitor, panels/tables). Do not create parallel mockups or standalone pages.
- Manual stages must expose a clear action from the working area. Auto stages must show progress and ownership without demanding a click.
- Every new action must stay consistent with:
  - role-based menu visibility (`ROLES`)
  - stage grouping (`GROUPS`)
  - the Audit Log
  - the Stage Policy (`MANUAL_STAGES` / auto)

## Data & workflow sources of truth

- `GRAVURE_AUTOMATION_MASTER_PLAN.md` — canonical stages, XML contract, safety rules, rollout gates.
- `engine/parse_jobcard.py` + `engine/rules.json` — parsed card fields, defaults, and warnings.
- `engine/ERP_SALES_ORDER_MAPPING.md` — Sales Order → AE ticket field map and provenance model.
- `orders/<JobNo>/` — parser output (`*_master.xml`, per-cylinder XML, `*_summary.md`).
- The dashboard is read-only to production; live state comes from `_job_state.json`.

## Data integrity — no guessing, ever

This overrides convenience everywhere: code, UI, reports, and chat answers.

1. **Never invent a value.** No silent fallbacks, no "sensible defaults", no
   plausible-looking placeholders. If a value is not present in a verified
   source, it is `UNKNOWN`.
2. **Never state an unverified fact.** Before asserting anything about ERP
   data, query it. Before citing a job number, check it exists. A value seen in
   a generated file is not evidence — check where that file got it from.
3. **Verify at the boundary.** Anything read from ERP is validated against the
   field map before use (`engine/verify_sales_order.py`). Anything derived from
   a rule is recorded with its rule id.
4. **Unknown blocks.** A missing required value stops the job at intake. It does
   not get a default, and it does not get sent to AE to be filled in later.
5. **Provenance travels with the value** — `SOURCE` (ERP field) / `DERIVED`
   (rule) / `UNKNOWN` (no source). The dashboard must be able to show which.
6. **Local files are not ground truth.** `orders/` may contain jobs that do not
   exist in ERP. Verify against ERP before treating output as real.
7. **Report uncertainty as uncertainty** — "not recorded in ERP", not a guess
   shaped like a fact.

## Filesystem writes — `KGAUTOMATION` only

- The NAS holds live production folders. The agent writes **only** inside a
  folder named `KGAUTOMATION`; `agent/main.py::safe_root()` refuses any other
  root (HTTP 400) and `assert_inside()` refuses paths that escape it.
- Never point `LOCAL_ROOT` / `NAS_ROOT` at a volume root, a parent share, or any
  existing production folder. `ALLOWED_ROOT_NAME` must stay `KGAUTOMATION`.
- No silent fallback: if the agent rejects a write, the dashboard reports it. The
  placeholder writer is dev-only and requires an explicit operator confirmation.
- Never delete or "tidy" anything on the NAS. Overwrite only rewrites the files
  the agent generates for that one Sales Order, after the operator confirms.

## Prepress station — installed workflow tools (verified 2026-12-26)

On `WIN-G7U86699CL0`, these Esko Automation Engine 22.11 components are
installed and available when authoring workflows. Detailed paths and shortcuts
are in `station/README.md` → "Installed station authoring tools".

- Automation Engine server: `C:\Esko\bg_prog_fastserver_v222` (data:
  `C:\Esko\bg_data_fastserver_v100`)
- Automation Engine Client 22.11 (Pilot / Shuttle):
  `C:\Esko\bg_prog_fastservercltnt_v222`
- Automation Engine Agent 22.11:
  `C:\Esko\bg_prog_fastserveragentnt_v222`
- Editor Connection Tools 22.11:
  `C:\Esko\bg_prog_fastserversyncernt_v222`
- **ArtPro Action List Editor 22.11**:
  `C:\Esko\bg_prog_fastserverapalent_v222\ArtProActionListEditor.app\Contents\Windows\ArtProActionListEditor.exe`
- **PitStop Profile Editor 22.11**:
  `C:\Esko\bg_prog_fastserverppent_v222\PitStopProfileEditor.app\Contents\Windows\PitStopProfileEditor.exe`
- **RunList Editor 22.11**:
  `C:\Esko\bg_prog_fastserverrlent_v222\RunListEditor.app\Contents\Windows\RunListEditor.exe`
- **Script Runner 22.11**:
  `C:\Esko\bg_prog_fastserverscrrunnt_v222` (`bin\egscrrun.exe`,
  `bin\egscrrunw.exe`; Preferences shortcut launches
  `classes\runscriptprefapp.jar`)
- Enfocus PitStop Pro 26.11 (Acrobat plug-in) and Adobe Acrobat (64-bit)
  26.003.22210
- **PitStop Pro 26.11 built-in Action Lists**:
  `C:\Program Files\Adobe\Acrobat DC\Acrobat\plug_ins\Enfocus\PitStop Pro Resources\Action Lists`
  (e.g. `Page\Separate channels - preserve spots.eal`). The AE 22.11
  server's own list is older at
  `C:\Esko\bg_data_fastserver_v100\PitStop\Action Lists\`; copy an action
  list from the PitStop Pro 26.11 folder when a newer built-in action is
  needed for an AE `PITSTOPTASK`, and keep both folders as reference.

Keep `C:\Esko\bg_prog_fastserver_v222\webapps\downloads` (the seven 22.11
installers) intact for repair/reinstall. Installing these tools does not change
the existing Forge Process or Forge Separation workflows.

## New machine / fresh clone

- `NEW_MACHINE_SETUP.md` is the only procedure for bringing this project up on
  another machine (VM, server, second laptop). Follow it as written.
- Start with `python scripts/bootstrap_check.py` — read-only; it must print
  `READY`. Setup runs no `--apply`, starts no second worker, and does not install
  `frappe_app/`.
- The repo tracks no `opencode.json` and no `.opencode/` on purpose: model,
  provider auth, skills and MCP servers are per-machine state, not project state.
