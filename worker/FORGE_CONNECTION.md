# Forge connection — ERPNext to the processing station

**Forge** is the only name shown to operators and admins. ERPNext is the control
plane; the worker on the NAS is the execution plane; files stay on the NAS.

```
ERPNext (Forge Pass queue)  <--- HTTPS out ---  gravure_forge.py (Container Station)
       ^                                            |  reads job file (never moves it)
       |                                            |  copies to staging inbox
       |                                            v
       |                         /share/FORGE_STAGING/inbox/<action>/<pass>__<file>
       |                         /share/FORGE_STAGING/inbox/<action>/<pass>.job.json
       |                                            |
       |                                            v
       |                         station bridge (runs as Administrator on the
       |                         engine box: NAS <-> local folders, starts the
       |                         workflow, hands the result back)
       |                                            |
       |                         /share/FORGE_STAGING/outbox/<action>/<pass>__* + <pass>.done
       |                                            |
       |                                            v
       |                         worker verifies, places output next to the source,
       |                         appends a Files row and a stage row, marks the
       |                         Forge Pass Done / Failed, cleans only its own
       |                         staging files
       |
Gravure Job → Files tab (Kreativ Files): tick rows → Forge selected → status/Retry
```

The worker never listens on a port and never calls the station directly. The
station only sees two shared folders, so the internal station trigger can later
change (a different watcher, an API adapter, etc.) without changing ERP or the
operator screen. The browser only talks to ERPNext; it never touches the
station or the NAS.

## 1. ERPNext schema

```
python scripts/build_forge_connection.py            # dry run, shows every change
python scripts/build_forge_connection.py --apply    # writes after approval
```

Creates (idempotent):

| Object | Purpose |
|---|---|
| `Forge Action` (child DocType) | rows on `Gravure Settings.forge_actions`: `code`, `label`, `engine_workflow` (admin reference only), `output_suffix`, `result_state` (`Converted` / `Generated`), `active` |
| `Forge Pass` (DocType) | the worker queue. One row per operator request; `status` = `Queued → Sent → Working → Done`, `Failed`, `Timed out`, `Cancelled`; stores source snapshot and output row/path |
| `Gravure Settings → Forge` | `forge_enabled` (off by default), `forge_station`, `forge_inbox`, `forge_outbox`, `forge_poll_seconds`, `forge_timeout_minutes`, `forge_stable_seconds`, `forge_max_parallel`, `forge_actions`, plus read-only worker heartbeat fields |

The script removes the old blank `ae_*` placeholder fields from **Gravure
Settings** and replaces them with the Forge section, and refuses to run if any
of those placeholders holds a value. `Gravure Job.ae_ticket` / `ae_job_id` are
not touched by this script; they are separate legacy fields.

`Forge Pass` grants create/read/write to the job editor roles (Gravure Intake,
Prepress, Imaging, CS, QC, Engraving), create/read/write to Gravure Worker,
full access to System Manager, and read-only to Gravure Viewer. The script also
adds read-only `Gravure Settings` permission for `Gravure Imaging` and
`Gravure Viewer` (the only job roles lacking it) so their Files tab can load
the Forge configuration; existing permission rows are passed through unchanged.

Nothing is written until `--apply` is run on purpose. `Forge enabled` stays off
after applying the schema — enabling is a separate deliberate step.

### Live settings

| Setting | Value |
|---|---|
| `forge_enabled` | on |
| `forge_inbox` | `/share/FORGE_STAGING/inbox` |
| `forge_outbox` | `/share/FORGE_STAGING/outbox` |
| `forge_poll_seconds` | 5 |
| `forge_stable_seconds` | 10 |
| `forge_timeout_minutes` | 20 |
| `forge_max_parallel` | 1 |
| `nas_root` | `/share/KGAUTOMATION` |
| `forge_actions` | one row: `process` / `Process` / suffix `_processed` / result `Converted` / active |

## 2. Staging folders on the NAS

Both paths must exist before Forge is enabled, must be absolute, and must be
**outside** the job root (`/share/KGAUTOMATION`). The worker refuses anything
inside the job root, so staging can never mix with live job files.

```
/share/FORGE_STAGING/                 (example name — pick what the station can see)
    inbox/
        .tmp/                          worker scratch copy (same filesystem, atomic rename)
        <action code>/                 one folder per Forge Action code
    outbox/
        <action code>/
```

`docker-compose.forge.yml` mounts `/share/FORGE_STAGING` as-is at the same path
inside the container; adjust the name in the compose file and in **Gravure
Settings → Forge** if you use a different share. The worker creates the action
subfolders on startup; the `inbox` and `outbox` folders themselves must already
exist on the NAS.

On this NAS the share is `forge_staging` and the DSM volume is
`FORGE_STAGING`. The worker writes `/share/FORGE_STAGING/...` inside the
container; the station reaches the same folders as
`\\192.168.31.15\forge_staging\...`.

## 3. Station contract

The station watches:

```
/share/FORGE_STAGING/inbox/<action code>/
```

and processes every file named:

```
<pass id>__<source filename>          e.g.  FP-2026-00001__graphics.pdf
```

Next to every staged file the worker writes the job spec:

```
/share/FORGE_STAGING/inbox/<action code>/<pass id>.job.json
```

The job spec carries the pass id, the action, the source fingerprint and the
job values the station needs (customer, design width and height, repeats,
steps, cylinder diameter, material width, print on, printing side). It is
written **before** the artwork appears, so the station never sees a file
without its job. It is removed with the rest of the pass's staging files.

The spec builder lives in `worker/forge_job_spec.py` and is used by both the
worker and the station bridge, so both sides always produce the same spec.

Rules the station workflow must follow:

1. **Do not touch the original job file.** The input in the staging inbox is a
   copy whose SHA-256 was verified against ERP. The station may move or delete
   its input copy when done; the worker also removes it after the pass ends.
2. **Keep the `<pass id>__` prefix on every output file** and write outputs to
   `/share/FORGE_STAGING/outbox/<action code>/`:
   ```
   FP-2026-00001__prepared.pdf
   ```
   The worker does not rely on the part after `__` for the primary output: the
   file whose extension matches the source becomes
   `<source stem><output suffix><extension>` in the source's folder (for
   example `graphics_prepared.pdf`). Extra outputs with other extensions are
   saved as `<source stem><suffix>_<rest>`.
3. **Signal completion** by writing an (empty or short text) marker after all
   output files are fully written:
   ```
   /share/FORGE_STAGING/outbox/<action code>/<pass id>.done
   ```
   If a workflow cannot write a marker, the worker falls back to accepting
   outputs that have been unchanged for `forge_stable_seconds` (default 10 s).
   The marker is preferred because it avoids guessing.
4. **Report failure** by writing:
   ```
   /share/FORGE_STAGING/outbox/<action code>/<pass id>.error
   ```
   containing a short reason. The pass becomes `Failed` and the text is shown
   in the error field and stage log.
5. One file per pass and one action folder per command. The worker allows only
   one active pass per source file + action; duplicates queued together are
   failed with a clear message.

The worker guarantees:

- source files are only read, never moved, renamed or modified;
- an existing file in the job folder is never overwritten: if the planned
  output name already exists with different content, the pass fails;
- if the same content is already there, the pass succeeds without duplicating
  it or its Files row;
- an output name equal to the source name is rejected (use a non-empty output
  suffix);
- the worker deletes only staging files that start with its own `<pass id>__`
  or equal `<pass id>.done` / `<pass id>.error` / `<pass id>.job.json` /
  `<pass id>.report.json`; it never tidies the job tree;
- every result is recorded in ERP: a new `Gravure File` row (state
  `Converted` or `Generated`, note "Forged from ..."), a `Forge · <label>` stage
  row (`DONE` or `FAILED`), and the Forge Pass row;
- the station's own notes (for example a prepress warning) are copied into the
  stage log and the pass log, so the reason is visible in ERPNext.

### The station itself

The workflow, the station script, the prepress core, the bridge and the station
configuration are documented in `station/README.md`. The station writes the
same `<pass id>__...` names into the outbox and the same `.done` / `.error`
markers, so the contract above is unchanged.

### The bridge (why there is one)

The Automation Engine master services run as `BGSYSTEM`. The NAS staging
share only admits the local `Administrator` identity — `BGSYSTEM` and `SYSTEM`
get `Access is denied`, and changing the share permissions does not help.

The engine therefore never touches the NAS. The bridge runs as `Administrator`
on the engine box and:

1. copies `<pass id>__<file>` and `<pass id>.job.json` from the NAS inbox into
   a local inbox the engine service account can read,
2. starts `swft/FORGE Process` for the local copy with
   `ae/ForgeWorkflowLauncher.java`,
3. copies the result, the report and the `.done` / `.error` marker back into
   the NAS outbox.

The bridge runs as the scheduled task `ForgeStationBridge` (interactive token
of `Administrator`, starts at log on, restarts on failure) and reports its
status on `http://127.0.0.1:8789/status` (loopback only).

While the worker container runs an older build that does not write the job
spec, the bridge can read the job from ERPNext itself (read only, GET
requests) and build the same spec. That fallback is a safety net; switch it
off once the worker writes the spec again.

## 4. Operator screen (Gravure Job → Files tab)

Source: `worker/gravure_files_tables.js` (Client Script **Gravure Job Files
Tables**, form view). Deploy or update it with:

```
python scripts/deploy_files_tables_script.py            # dry run
python scripts/deploy_files_tables_script.py --apply    # writes after approval
```

The **Forge** controls appear only on the **Kreativ Files** table and only when
`Forge enabled` is on in Gravure Settings. All other tables and the Unfiled
warning block are unchanged. The script only calls ERPNext; it never talks to
the station or the NAS.

- **Queueing:** choose an active Forge action from the dropdown (labels come
  from `Gravure Settings → Forge actions`), tick one or more eligible file rows
  and click **Forge selected**. Each ticked row creates one `Forge Pass` with
  status `Queued`, carrying the source row snapshot (`source_file`,
  `source_filename`, `source_path`, `source_sha256`, `source_size`,
  `action_code`, `action_label`, `requested_by`). The worker validates and fills
  the remaining fields.
- **Eligibility:** a row can be ticked when it has a `filename`, `full_path` and
  `sha256`, is not `Pending` / `Failed` / `Superseded`, and has no active Forge
  pass (`Queued`, `Sent` or `Working`) for the same file + action. Ineligible
  rows show a disabled checkbox with the reason in its tooltip.
- **Status:** the row's **Forge** column shows the active pass badge
  (`Queued → Sent → Working`) with elapsed time, `Done` with the output filename,
  or `Failed` / `Timed out` / `Cancelled` with the short error. Failed-style
  states get a **Retry** button that queues a new pass using the same action
  (refused if the action is no longer active or the row/action changed).
- **Live updates:** the script polls this job's Forge Passes every 5 seconds.
  When a new `Done` pass has an output row the form does not show yet, and the
  form has no unsaved edits, it reloads the job once to pull in the new
  `Gravure File` row. Timers stop when the form is no longer the active form.
- **Permissions:** Forge Passes are read/created through normal ERPNext
  permissions (`Forge Pass` DocType). A user without read access to Gravure
  Settings gets the existing Files tables without Forge controls.

## 5. Running the Forge worker

Same NAS folder as the main worker (`/share/Container/gravure-worker/`):

```
gravure_forge.py      forge_job_spec.py      folder_rule.py
gravure_worker.py     worker.env
```

`worker.env` is the existing one — never commit it. The Forge worker does not
need any new credentials. Launch it as its own container using
`docker-compose.forge.yml` (service `gravure-forge`), with these volumes:

| Host folder | Container path | Mode |
|---|---|---|
| `/share/Container/gravure-worker` | `/app` | read-only |
| `/share/KGAUTOMATION` | `/share/KGAUTOMATION` | read/write |
| `/share/FORGE_STAGING` | `/share/FORGE_STAGING` | read/write |

Commands (inside the container or locally with the same env vars):

```
python gravure_forge.py --check      # ERP auth, settings + paths + action validation, queue counts; no writes
python gravure_forge.py --once       # one poll, then exit
python gravure_forge.py              # poll forever (container command)
```

`--check` validates the Forge configuration even while `Forge enabled` is off
and exits non-zero if anything would block the worker, then reports how many
passes are queued/active. `FORGE_ROOT`, `FORGE_INBOX`, `FORGE_OUTBOX` exist only
for local testing and override the corresponding settings; `FORGE_ROOT` must
still end in `KGAUTOMATION`.

The container mounts the worker folder read-only, so a new build of
`gravure_forge.py` is only used after the container is restarted in Container
Station.

## 6. Pilot checklist (after the open items are answered)

1. Create the staging share and folders on the NAS; confirm the station can
   read/write its action folders.
2. On the station, build the new dedicated workflow in a test state. Do not
   edit any existing production workflow. Point a test hot folder at the action
   folder and verify it writes `<pass>.done` (or rely on settle time).
3. Apply the ERP schema after approval:
   `python scripts/build_forge_connection.py --apply`.
4. In **Gravure Settings → Forge**: add one action row (for example code
   `prepare`, label `Prepare PDF`, output suffix `_prepared`, result state
   `Converted`, active), fill the station label and staging paths, keep
   `Forge enabled` **off**, save.
5. Deploy the Files-tab client script after approval:
   `python scripts/deploy_files_tables_script.py --apply`. Open a test job:
   the existing Files tables render as before and no Forge controls are shown
   because `Forge enabled` is off.
6. Start the Forge container and run `--check`: it should validate the paths,
   folders and actions, report how many passes are queued/active, and note that
   the worker will idle while Forge is disabled. Fix any `CONFIG ERROR` first.
7. Enable `Forge enabled`, open a scratch job with one eligible Kreativ Files
   row, queue one pass via **Forge selected** and watch logs:
   `SENT` → station output → `DONE` or a clear `FAILED`.
8. Verify on the NAS that the output is next to the source, the source is
   byte-identical to before, ERP received the new Files row + `Forge · <label>`
   stage row, and the row's Forge status reached `Done` (and the new output row
   appears in the table after the automatic reload). Only then announce the
   Forge button to operators.

### What the first pilot showed

Pass `FP-2026-0003031` (job `KG2627070043`, `KG2627070276.pdf`) ran the whole
loop on 2026-12-17: worker staged the file, the bridge built the job spec and
started `swft/FORGE Process`, the station wrote
`KG2627070276_processed.pdf` (124,622 bytes) into the source folder in
`Customer Files`, the worker created the Files row and marked the pass `Done`.
The source file stayed byte-identical.

Two findings from that run:

- the artwork does not have the aspect ratio of the design repeat (scaled
  height 247.52 mm against the 108.60 mm the order asks for) and carries no
  bleed. The prepress reported both as warnings; it did not distort the file.
  An operator or engineer has to decide what the right repeat is.
- the container still ran the older worker build, so the worker did not write
  the job spec (the bridge did) and did not add the `Forge · Process` stage row
  to the job. Restarting the container in Container Station fixes both.

## 7. Offline tests

```
python scripts/test_forge_connection.py   # schema plan + worker loop (32 tests)
python scripts/test_forge_ui.py           # Files-tab client script in headless Edge/Chrome
python scripts/test_forge_station.py      # prepress core + Run Script wrapper (11 tests)
python scripts/test_forge_bridge.py       # the bridge: intake, spec fallback, file rules (10 tests)
```

`test_forge_ui.py` runs the real `worker/gravure_files_tables.js` in a headless
browser with a small ERPNext stub (skips the browser test if no Chromium/Edge is
installed). No ERP, NAS or station is contacted by any of the tests.

## 8. Open items before live use

- Restart the Forge worker container so the new build (job spec + `Forge ·
  Process` stage row) is in use, and switch the bridge's ERPNext fallback off.
- The real trap distances in `station/profiles.json` (still `REPLACE`).
- A CDR converter, or a written rule that CDR files are refused.
- The artwork of the test job does not match the repeat of the order: decide
  the rule (scale to the width and report, or refuse) with the shop.
- The separation step (`Optimize PDF Separations (Classic)`) is not part of the
  workflow yet.
- Whether to remove the separate legacy `Gravure Job.ae_ticket` / `ae_job_id`
  fields later (not part of the Forge schema script).
