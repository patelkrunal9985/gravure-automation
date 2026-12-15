# gravure_automation

Frappe / ERPNext app for gravure job intake, NAS folder automation and prepress
orchestration.

**Status: phase 1a — DocTypes only.** No worker, no AE integration. The action
buttons record a `PENDING` stage row and say so; they do not report work that has
not happened.

## What is in here

| DocType | Type | Purpose |
|---|---|---|
| `Gravure Job` | main | One document per Sales Order. Autonamed by `so_number`. |
| `Gravure Job Param` | child | Provenance: parameter → source → rule id |
| `Gravure Job File` | child | Files with role, size and SHA-256 |
| `Gravure Job Stage` | child | Stage, mode (AUTO/MANUAL), owner, tool, state |
| `Gravure Settings` | single | NAS root, AE paths, shop rules, verified flag |

## The one rule that matters

`Gravure Job.before_submit()` throws when any required parameter has no verified
source. It does not apply a default. A draft stays saveable so the job is visibly
blocked rather than silently completed.

Sources are `SOURCE`, `DERIVED` (must carry a rule id) or `UNKNOWN`.
`UNKNOWN` never passes.

## Install on the target site

Copy this folder to the bench, then:

```bash
# 1. register the app
bench get-app /path/to/gravure_automation

# 2. install on the site
bench --site krunal.kreativgravures.com install-app gravure_automation

# 3. sync schema
bench --site krunal.kreativgravures.com migrate

# 4. restart
bench restart
```

`after_install` creates the eight `Gravure *` roles. DocType permissions already
reference them.

If `bench get-app` refuses a local path, push the folder to a git repo and use
`bench get-app <repo-url>`.

## Verify it worked

1. `/app/gravure-job` — list view opens
2. Create a job, leave **Screen ruling** empty → save is allowed, submit is not
3. Fill a value but no provenance row → submit refused: *"has a value but no
   provenance row"*
4. Set the row to `DERIVED` with no rule id → refused
5. Set `SOURCE` → submit proceeds

## Known gaps (phase 1b onward)

- Workflow / states not yet installed — no `workflow_state` field yet
- No worker: `Create Folders`, `Convert to PDF`, `Run Prepress` only queue a row
- `Gravure Settings.ae_hotfolder`, `ae_ticket`, `navigator_hotfolder` are blank
  because those values are **not yet confirmed by the plant**
