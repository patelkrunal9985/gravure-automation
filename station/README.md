# Forge station — the processing side

Everything in this folder runs on the machine that hosts the workflow engine.
It is the only part of Forge that touches the workflow engine, and (through
the bridge) the only part that writes into the NAS staging folders.

```
ERPNext  ->  Forge worker (NAS)  ->  staging inbox  ->  bridge  ->  local inbox
                                                                        |
                                                          FORGE Process workflow
                                                                        |
                                         local outbox  <-  Forge-Process.ps1
                                                |
                                           bridge  ->  staging outbox
                                                |
                                     Forge worker saves the result next to the
                                     source file and records it in ERPNext
```

## Why there is a bridge

The Automation Engine master services run as the `BGSYSTEM` service account.
The NAS staging share only admits the local `Administrator` identity:

| identity | NAS staging share |
|---|---|
| `Administrator` (interactive token) | allowed |
| `BGSYSTEM` | `Access is denied` |
| `SYSTEM` | `Access is denied` |

So the engine cannot read a staged file and cannot write a result. Changing
the share permissions did not help (the denial is on the share itself), and
the engine must not be run as an administrator.

The bridge therefore runs as `Administrator` and does the three things that
need NAS access:

1. it copies a staged file (and its job spec) from the NAS inbox into a local
   inbox that the engine service account can read,
2. it starts the FORGE Process workflow for that local copy,
3. it copies the result, the report and the `.done` / `.error` marker back into
   the NAS outbox, where the Forge worker picks them up.

The engine itself never sees a NAS path and never gets ERP credentials.

## Files

| File | Where it lives on the station | What it does |
|---|---|---|
| `Forge-Process.ps1` | `<engine data>\Scripts\PowerShell\` | The Run Script task calls this. It reads the job spec, runs the prepress, writes the result into the local outbox and writes the `.done` / `.error` marker. |
| `forge-station.json` | next to `Forge-Process.ps1` | All station settings: local staging roots, python path, prepress script, log folder, CDR converter. |
| `Forge-Prepress.py` | `<custom data>\dat\Gravure\` | The prepress core: scales the artwork to the repeat the order asks for, sets trim / bleed / media boxes, writes the JSON report. |
| `profiles.json` | `<custom data>\dat\Gravure\` | Bleed, trap profile, separation order, effective resolution floor, per customer / substrate overrides. |
| `forge_bridge.py` | `<custom data>\dat\Gravure\Forge\` | The NAS ↔ engine bridge. Polls the NAS inbox, copies files in, starts the workflow, copies the result back. |
| `forge-bridge.json` | next to the bridge | Bridge settings: NAS roots, local root, engine host, ticket, java, job folder, retries, the ERPNext fallback. |
| `forge_erp.py` | next to the bridge | Read-only ERPNext client, used only by the fallback below. |
| `forge_job_spec.py` | next to the bridge (copy of `worker\forge_job_spec.py`) | The job spec builder, shared with the worker so both sides produce the same spec. |
| `install_forge_station.ps1` | repository | Copies all files above onto the station, backing up what it replaces. |
| `install_forge_bridge_task.ps1` | repository | Registers the scheduled task that keeps the bridge running. |

```
powershell -ExecutionPolicy Bypass -File station\install_forge_station.ps1
powershell -ExecutionPolicy Bypass -File station\install_forge_bridge_task.ps1
```

## The scheduled task

| Setting | Value |
|---|---|
| Name | `ForgeStationBridge` |
| Runs as | `WIN-G7U86699CL0\Administrator`, interactive token, highest privileges |
| Starts | when that account logs on |
| Restart | 3 times, one minute apart |
| Command | `"C:\Program Files\Python312\python.exe" "C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\forge_bridge.py"` |

The interactive token is deliberate: the NAS access needs the interactive
session of `Administrator`. The task therefore stops when that account logs
off. A task with a stored password would behave the same, but the password is
not stored anywhere in this repository.

The bridge writes its status on `http://127.0.0.1:8789/status` (only on the
loopback interface). That port is also the single instance guard: a second
bridge would exit instead of launching the same workflow twice.

## Configuration (`forge-station.json`)

| Key | Meaning |
|---|---|
| `inbox_root` | **Local** inbox the engine reads. `C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\inbox` |
| `outbox_root` | **Local** outbox the engine writes. `...\Forge\outbox` |
| `profiles_path` | The prepress profile file. |
| `python` | Python interpreter. Needs `pypdf`. |
| `prepress_script` | Path to `Forge-Prepress.py`. |
| `log_dir` | Every run is appended to `forge-events.jsonl` here. |
| `output_suffix` | Fallback suffix when the job spec does not carry one. The ERP action row is the real source. |
| `cdr_converter` | Command template for CDR to PDF. `{input}` and `{output}` are replaced. Empty means CDR is refused with a clear error. |

The engine copies the script into `%TEMP%` before it runs it, so the
configuration next to the script is not always there. The script therefore
looks the configuration up in a fixed order and the installed location is the
fallback:

```
$env:FORGE_STATION_CONFIG
<next to the script>\forge-station.json
C:\Esko\bg_data_fastserver_v100\Scripts\PowerShell\forge-station.json
C:\Esko\bg_data_custom_v010\dat\Gravure\forge-station.json
```

## Configuration (`forge-bridge.json`)

| Key | Meaning |
|---|---|
| `nas_inbox_root` / `nas_outbox_root` | The NAS staging share, as a UNC path. |
| `local_root` | The local bridge folder with `inbox`, `outbox`, `jobs` and the state file. |
| `ae_host` / `ae_ticket` | The engine host and the workflow to start: `swft/FORGE Process`. |
| `ae_user` | The engine user the task runs as (`AE2211`). |
| `job_folder` | Local folder the engine writes its task output into. Must be local, the engine creates `<job folder>\AEScriptOut\<short id>` as `BGSYSTEM`. |
| `java` / `classpath` / `launcher` | How the workflow is started (`ForgeWorkflowLauncher`). |
| `max_attempts` / `retry_seconds` | How often a failed infrastructure attempt is repeated before an `.error` marker is written. |
| `keep_local_files` | Keep the local copies after a successful delivery. Off by default. |
| `http_port` | The status port on the loopback interface. |
| `erp_fallback` | See below. |

### The ERPNext fallback

The worker writes `<pass id>.job.json` next to every staged file. While the
Forge worker container still runs an older build it stages the file without
that spec, and the pass would sit in the inbox forever.

While `erp_fallback.enabled` is true the bridge reads the job from ERPNext
itself (GET requests only) and builds the same spec with the same builder the
worker uses. The credentials are read at run time from the worker's own file
on the NAS (`\\192.168.31.15\container\gravure-worker\worker.env`) and are
never copied onto this box, logged or committed.

**The fallback is off since 2026-12-17.** The container runs worker build 1.1,
which writes the job spec and the parameter ticket itself; the bridge now only
picks up a staged file when the worker's own spec is there, so nothing is
guessed. The fallback is a safety net for an older build, not the intended
path: switch it on only if the container is rolled back to a build older than
1.1.

## The job spec

The worker writes `<pass id>.job.json` next to every staged file. It contains
the pass id, the action, the source fingerprint and the job values the
prepress needs:

```
pass_id, action_code, action_label, output_suffix, result_state
job, customer, job_type
source_filename, source_sha256, source_size
design_width_mm, design_height_mm        <- the repeat the artwork must reach
repeats, steps, cylinder_diameter_mm, full_width_mm, material_width_mm
print_on, printing_side
target_width_mm, target_height_mm, target_source
job_checks                                 <- cross checks, reported not corrected
```

The repeat is the **design tile**: `design_width x design_height`. The order
repeats it `repeats` times across and `steps` times around the cylinder, so
`design_width x repeats` must equal the material width and
`design_height x steps` must equal the cylinder circumference. When the job
record disagrees with itself, the mismatch is reported as a warning; nothing
is corrected silently.

If the job has no design size the worker stops the pass before anything is
staged, so the operator sees the reason in ERPNext instead of a failure on
the station.

## What the prepress does

1. Reads the source PDF (a CDR is converted first, when a converter is set up).
2. Takes the design area from the source **TrimBox** (fallback: BleedBox, then
   MediaBox — `design_box_source` in the profile).
3. Scales the artwork so the design area is exactly `design_width` wide. The
   height follows the source aspect ratio; if it does not match
   `design_height` the difference is reported, because the repeat around the
   cylinder is fixed by the width.
4. Sets the page boxes:

   ```
   TrimBox  = the design repeat
   BleedBox = trim + profiles.bleed_mm
   MediaBox = bleed + profiles.safety_margin_mm
   ```

5. Checks the bleed the source actually carries and the effective resolution
   of every embedded raster after the scaling, and reports both.
6. Writes the output PDF and a JSON report with every number that was used.

Nothing is ever written over: if the outbox already holds a file with the
same name but different content, the pass fails instead.

### Big artwork (up to a gigabyte)

A print artwork can easily be a gigabyte, so nothing in the chain reads a
whole file into memory and nothing keeps a second copy of it on the disk:

- **The content stream is never parsed.** The scale is put into a small
  stream in front of the original one (`q <matrix> cm`) and the graphics
  state is closed behind it (`Q`). The original bytes are copied as they
  are. This also avoids the pypdf limit of 75 MB, which refused a normal
  Illustrator file.
- **The image resolution check skips a big content stream.** When the
  content is bigger than 8 MB the images are collected from the resource
  dictionaries instead. The placement is then an estimate, and the report
  says that the resolution could not be measured instead of guessing.
- **The pypdf limits are raised** so a stream of more than 75 MB is accepted
  at all.
- **The result is moved, not copied.** The prepress writes into the work
  folder, the result is moved into the outbox and linked into the
  Automation Engine output. A gigabyte artwork therefore needs about its own
  size free on the station, not three times.
- **The free space is checked** before the prepress and before every copy.
  When the disk is too full the pass fails with the numbers instead of
  filling the station up halfway through.
- The pypdf reader holds the encoded streams of the file in memory while the
  output is written, so a gigabyte artwork needs roughly one gigabyte of
  free memory. The station has 16 GB.

A file bigger than `max_source_mb` in the profile (4 GB by default) is
refused with a clear reason instead of taking the station down.

## The workflow

The live workflow is `swft/FORGE Process`, stored on the ticket server as
`C:\Esko\bg_data_fastserver_v100\TICKETS\2394IL13`.

```
name:   swft/FORGE Process
task:   Run Script
        Script type:  PowerShell Script
        Script file:  Forge-Process.ps1
        Script assistant: NONE
        Script parameters:  (none - everything is in forge-station.json)
        Run on:      Automation Engine (the master server runs Run Script)
step label:  FORGE - Prepare
```

Canvas:

```
Start  ->  FORGE - Prepare  ->  OK
```

Warnings (exit code 1) also route to `OK`; errors (exit code 2) end in the
error branch.

**`Script assistant` has to be `NONE`.** With `AE` the engine asks the script
runner for `runScriptContentsRaw`, which does not exist on this build
(`NoSuchMethodException`), and the task fails before the script starts.

The task is a **lightweight** task, so it always runs on the master server and
does not need a container of its own.

The script gets the input file from the ticket and the output folder from the
task; the staging inbox and outbox come from `forge-station.json`. A pass
therefore needs no ticket parameters at all, which keeps the workflow simple
and the configuration in one auditable file.

Exit codes: `0` ok, `1` warning, `2` error.

### How the workflow was authored

The Pilot editor cannot be driven on this box (the remote input is blocked by
the session, `SendInput` fails with error 5). The workflow was therefore
written programmatically as a ticket and saved through the client library's
own `Save` call, so the server stores exactly the bytes that were reviewed:

| Tool | What it does |
|---|---|
| `ae\build_forge_workflow.py` | Builds the ticket and the workflow XML from `ae\templates\`. It rebuilds a known engine ticket byte for byte as a self test. |
| `ae\ForgeTicketTool.java` | Saves and lists tickets on the ticket server (port 8118, reached through BGMD on 8088). |
| `ae\ForgeWorkflowLauncher.java` | Starts a ticket with an input file and waits for the task to end. This is what the bridge calls. |
| `ae\ForgeCfsTool.java` | Dumps the CFS tree, used to find out which script runners are registered. |
| `ae\verify_workflow.py` | Reads the stored ticket back and compares it with the generated one. |
| `ae\bg_ticket.py` | Small helper around the ticket server protocol. |

The launcher builds the `file://` URL by hand: `BG_TURL.LocalToBG_TURL` is not
available in this client library (`UnsatisfiedLinkError`). The path in that URL
is percent encoded (UTF-8, the drive letter colon included). Without the
encoding a file name with a space — `aloo lelo kanda lelo.pdf` for example —
makes the URL parser fail with `FromHex:illegal char` and no task is created
at all.

### Testing it without the worker

The script can be run by hand exactly the way the engine runs it:

```
powershell -ExecutionPolicy Bypass -File "<engine data>\Scripts\PowerShell\Forge-Process.ps1" ^
  "<inbox>\<action>\<pass id>__<file>.pdf" "<some output folder>"
```

It expects `<pass id>.job.json` next to the staged file. After a run the
outbox holds:

```
<pass id>__<source stem><suffix>.pdf    the result
<pass id>.report.json                   every number that was used
<pass id>.done                          the warnings, or an empty file
```

or, on failure:

```
<pass id>.error                         the reason
```

## CDR input

There is no CDR converter on this box yet. A CDR is refused with a clear
message instead of being guessed at. When a converter is proven, put it in
`cdr_converter` and nothing else has to change.

## What is still open

- The trap distance in `profiles.json` is still `REPLACE`. The prepress does
  not trap; the separation step does, and it needs the real shop value.
- The separation order `C, M, Y, K` is carried in the profile and reported in
  the prepress report. Applying it to the PDF is a separate workflow step
  (`Optimize PDF Separations (Classic)`) that is added after the first pass
  has been verified by hand.
- The artwork found in the test job does not have the aspect ratio of the
  design repeat. The prepress reports that instead of distorting the file.
- The Forge worker container still runs an older build, so the worker does
  not write the job spec and does not add the `Forge · Process` stage row to
  the job. Both are in the new build in `worker\gravure_forge.py`; restarting
  the container in Container Station picks it up.
