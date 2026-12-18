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

## Redraw work from customer proof / picture PDFs

Proof PDFs and picture PDFs (no live fonts/text, outlined letters or raster
images) are not normal Forge inputs: they are redraw references. The Forge
prepress report labels every page `content_profile` (live text runs, raster
images, drawn paths, classification) and raises a warning when it measures
0 live text runs with artwork present. That warning does not block an outlined
final, but it tells the operator to rule whether the file is a customer
proof/picture reference needing redraw. The artist workflow for those files —
editable OCR draft, close-match font candidate list for the artist to verify,
and the mandatory human check before customer proof or engraving — is
documented in `../REDRAW_ASSIST.md` and built by
`../scripts/redraw_assist.py`. Font candidates are never treated as confirmed
and are never substituted silently.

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
6. Checks the line widths and the text sizes against the engraving stylus, and
   reports what the Ohio GT cannot hold (see below).
7. Embeds the output intent of the print condition and the PDF/X-4
   identification, writes the output PDF and a JSON report with every number
   that was used.

Nothing is ever written over: if the outbox already holds a file with the
same name but different content, the pass fails instead.

### The parameters (Ohio GT Vision 3, 120 micron stylus)

The profile in `profiles.json` carries the values for the **Ohio GT Vision 3
electronic engraving head** with a **120 micron stylus**. They are the
industry defaults for gravure; the ones that really belong to the press or to
the cylinder maker are marked in the file and are only reported.

| Parameter | Value | Why |
|---|---|---|
| bleed | 3.0 mm (paper), 5.0 mm (film) | 0.125 in is the standard bleed; film and wide repeats get more because the web stretches |
| safety margin | 3.0 mm | on the Ohio GT this is the overcut room for the doctor blade, which wipes a narrow band off the cylinder |
| trap | 0.10 mm (paper), 0.15 mm (film) | gravure registers to about 0.05 mm between cylinders, so the trap only has to cover the register; film moves a little more, white is knocked out instead of trapped |
| minimum line | 0.12 mm | the width of the engraving stylus: a thinner line cannot hold ink |
| minimum text | 2 pt | the shop's working minimum text size; anything smaller is reported as a warning only (previously 8 pt, a conservative stylus-based estimate) |
| screen | 150 lpi (about 59 lines/cm) | the standard screen of the Vision 3; the screen and the dot gain are handled at the RIP, so the artwork stays continuous tone |
| total ink | 300 % (paper), 280 % (film) | belongs to the press and the ink; reported, never corrected |
| rasters | 200 dpi minimum, 300 dpi preferred | at 150 lpi the screen cannot hold more detail than that |
| separations | C, M, Y, K | the standard order |
| output | PDF/X-4 with an embedded output intent | what the ArtiosCAD based cylinder maker expects; the default ICC is PSO Coated v3 (FOGRA51) from the Esko colour management data and has to be replaced by the shop's own characterised profile |

The file is **continuous tone**: the engraving head does the screening, so the
prepress never halves the artwork itself.

What the prepress can measure and report:

- the repeat against the order (design width, design height, repeats, steps,
  cylinder diameter) — a disagreement is reported, never corrected;
- the bleed the source really carries after the scaling;
- the effective resolution of every raster;
- every line width and every solid feature against the stylus;
- every text size against the minimum.

What it cannot measure without a rasteriser (not installed on the station):
the total ink coverage, the dot gain, the overprint and the registration of
the separations. Those are checked in the RIP or by the cylinder maker.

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

**The shop works with PDF only.** A CDR is refused with a clear message
instead of being guessed at, and the production file is the PDF.

For the record, if a CDR ever has to be accepted: the CorelDRAW files in
circulation are version 22 to 27, and only CorelDRAW itself reads those
reliably. The modern CDR format is proprietary and undocumented, the free
reader (libcdr in LibreOffice) only covers the old versions and distorts the
artwork, and the ArtiosCAD 22.07 that is installed here is from 2019 and
predates those versions. Writing a converter for it is not realistic for
production. If it is ever needed, CorelDRAW is driven through its COM
interface from the station script and exports the PDF; the station already has
the `cdr_converter` slot for that.

## What is still open

- The trap distance is now an industry default (0.10 mm paper, 0.15 mm film)
  and is reported, but the cylinder maker's own value has to replace it in
  `profiles.json`. The prepress does not trap; the separation step does, and
  it needs the real shop value.
- The output intent is PSO Coated v3 (FOGRA51). The shop's own
  characterised profile (the one the Ohio GT Vision 3 is set up with) has to
  replace it in `profiles.json`.
- The separation order `C, M, Y, K` is carried in the profile and reported in
  the prepress report. Applying it to the PDF is a separate workflow step
  (`Optimize PDF Separations (Classic)`) that is added after the first pass
  has been verified by hand.
- The total ink coverage, the dot gain, the overprint and the registration of
  the separations are not measured: that needs a rasteriser, which is not on
  the station.
- The artwork found in the test job does not have the aspect ratio of the
  design repeat. The prepress reports that instead of distorting the file.
