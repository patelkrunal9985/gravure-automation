# gravure_automation

Frappe / ERPNext app for gravure job intake, NAS folder automation, Forge
process/separation passes and prepress workflow.

This app package is generated from the verified live ERP setup. Installing it
on a new site creates the complete Gravure/Forge configuration. It does **not**
copy production business records.

## What installs

| Object | What is created |
|---|---|
| DocTypes | `Gravure Job` (76 fields incl. hidden `workflow_state`), `Gravure File`, `Gravure Param`, `Gravure Stage`, `Gravure Settings`, `Forge Pass`, `Forge Action` |
| Roles | `Gravure Intake`, `Gravure Prepress`, `Gravure Imaging`, `Gravure QC`, `Gravure CS`, `Gravure Engraving`, `Gravure Worker`, `Gravure Viewer` |
| Workflow | `Gravure Prepress` on `Gravure Job` — 12 states, 16 transitions, `Create Folders` guarded by `doc.job_folder not in (None, "")` |
| Workflow masters | 12 `Workflow State` records and 14 `Workflow Action Master` records |
| Settings | `Gravure Settings` seeded with the live values: NAS root/SMB root, ERP URL, upload/scan/worker/Navigator/Forge settings, and both `Forge Action` rows (`process` and `separation`) |
| Client Scripts | `Gravure Job Artwork Upload`, `Gravure Job Files Tables`, `Gravure Job Auto Refresh` (exact live scripts) |
| Controllers | `GravureSettings` root-name guard and the `GravureJob` separation server methods (`pass_separation`, `reject_separation`, `get_separation_report`, `get_output_folder_path`, `queue_stage`) |

Not seeded on purpose:

- `Gravure Job` and `Forge Pass` records — those are site-specific Sales Order
  transactions.
- User accounts and role assignments — users differ per site.
- Worker heartbeat fields (`worker_last_seen`, `worker_last_error`) — they stay
  empty until a worker actually connects to the new site.

`Gravure Settings.allowed_root_name` must stay `KGAUTOMATION`; the controller
refuses any other root.

## Install on a new site

Copy the app folder to the bench server, then:

```bash
bench get-app /path/to/frappe_app/gravure_automation
bench --site <site-name> install-app gravure_automation
bench --site <site-name> migrate
bench restart
```

If `bench get-app` expects a git URL, push `frappe_app/gravure_automation` as
its own repo (or clone/copy that folder into `apps/` on the bench) and use
`bench get-app <repo-url>`.

`after_install` is idempotent: it creates anything missing and never overwrites
existing roles, workflow, settings or Client Scripts.

## Verify after install

1. Role List contains all eight `Gravure *` roles.
2. Workflow list shows `Gravure Prepress` active on `Gravure Job` with 12 states
   and 16 transitions.
3. Open **Gravure Settings**: NAS root `/share/KGAUTOMATION`, allowed root
   `KGAUTOMATION`, SMB root `\\KREATIV\KGAUTOMATION`, ERP URL set, Forge
   station `AE-MASTER-01`, Forge inbox/outbox POSIX paths, and two active Forge
   Actions (`Process`, `Separation`).
4. Open a new **Gravure Job** form: upload panel, four Files tables, auto-refresh
   controls and workflow actions are present. The Gravure Job list starts empty
   — create jobs from the new site's own Sales Orders.
5. `Client Script` list shows the three Gravure Job scripts enabled.

## Keeping the app in sync with live

From the repo root, with `engine/.env` configured for the live ERP:

```powershell
python scripts\sync_live_doctypes_to_app.py --check
```

Re-run without `--check` to regenerate DocType JSON, `data/setup.json` and the
three client-script files from live. The generator only reads live ERP data; it
never writes to the ERP.
