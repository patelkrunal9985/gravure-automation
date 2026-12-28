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

## Installed station authoring tools

Verified on `WIN-G7U86699CL0` on 2026-12-26. These are installed for authoring
and editing Automation Engine workflows, action lists, PitStop profiles, run
lists and scripts. They supplement the programmatic workflow tools in `ae\`;
they do not change the live Forge Process or Forge Separation flow.

| Tool | Install root / launch target | Notes |
|---|---|---|
| Automation Engine 22.11 server | `C:\Esko\bg_prog_fastserver_v222` | Data: `C:\Esko\bg_data_fastserver_v100`. Registry version `22.2.0.201`. |
| Automation Engine Client 22.11 | `C:\Esko\bg_prog_fastservercltnt_v222` | Pilot, Shuttle and Diagnostics shortcuts (`pilot2.jar`, `shuttle.jar`, `bgmmon.jar`). |
| Automation Engine Agent 22.11 | `C:\Esko\bg_prog_fastserveragentnt_v222` | Agent preferences shortcut exists. |
| Automation Engine Editor Connection Tools 22.11 | `C:\Esko\bg_prog_fastserversyncernt_v222\AutomationEngineSyncer.app\Contents\Windows\AutomationEngineSyncer.exe` | Start Menu shortcut. |
| **Automation Engine ArtPro Action List Editor 22.11** | `C:\Esko\bg_prog_fastserverapalent_v222\ArtProActionListEditor.app\Contents\Windows\ArtProActionListEditor.exe` | Desktop + Start Menu shortcut. |
| **Automation Engine PitStop Profile Editor 22.11** | `C:\Esko\bg_prog_fastserverppent_v222\PitStopProfileEditor.app\Contents\Windows\PitStopProfileEditor.exe` | Desktop + Start Menu shortcut. |
| **Automation Engine RunList Editor 22.11** | `C:\Esko\bg_prog_fastserverrlent_v222\RunListEditor.app\Contents\Windows\RunListEditor.exe` | Desktop + Start Menu shortcut. |
| **Automation Engine Script Runner 22.11** | `C:\Esko\bg_prog_fastserverscrrunnt_v222` | `bin\egscrrun.exe`, `bin\egscrrunw.exe`, `classes\runscriptserver.jar`; Preferences shortcut uses `classes\runscriptprefapp.jar`. |
| Enfocus PitStop Pro 26.11 | `C:\Program Files\Adobe\Acrobat DC\Acrobat\plug_ins\Enfocus\` | Acrobat plug-in, installed 2026-12-22. |
| Adobe Acrobat (64-bit) 26.003.22210 | `C:\Program Files\Adobe\Acrobat DC\` | Installed 2026-12-22. |

The four web-app installers for ArtPro Action List Editor, PitStop Profile
Editor, RunList Editor and Script Runner were installed from
`C:\Esko\bg_prog_fastserver_v222\webapps\downloads` on 2026-12-26. Keep that
folder and its seven 22.11 installers intact for repair/reinstall.

**PitStop Pro 26.11 built-in Action Lists** live at
`C:\Program Files\Adobe\Acrobat DC\Acrobat\plug_ins\Enfocus\PitStop Pro Resources\Action Lists`
(for example `Page\Separate channels - preserve spots.eal`). The AE 22.11
server's own list is older at
`C:\Esko\bg_data_fastserver_v100\PitStop\Action Lists\`. Copy an action list
from the PitStop Pro 26.11 folder into the AE server's Action Lists folder
when an AE `PITSTOPTASK` needs a newer built-in action; keep both folders
intact for future workflow authoring.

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

## Runner placement

Keep the runner (Automation Engine + PitStop + `forge_bridge.py`) on the
Windows prepress station, next to the installed PitStop/Acrobat and the engine
data folders. The NAS remains the worker/data plane: the Forge worker stages
files there and saves results, while the bridge runs as the interactive
`Administrator` account to move only the pass files between the NAS staging
share and the engine's local folders. Do not move the runner to the NAS
container: PitStop/Acrobat and this Automation Engine installation are on
Windows, and the staging share does not admit the engine's `BGSYSTEM`
account. A dedicated Windows prepress VM is the scale-out option if the
shared station becomes contended.

## Files

| File | Where it lives on the station | What it does |
|---|---|---|
| `Forge-Process.ps1` | `<engine data>\Scripts\PowerShell\` | The Run Script task calls this. It reads the job spec, runs the prepress, writes the result into the local outbox and writes the `.done` / `.error` marker. |
| `Forge-Separation.ps1` | `<engine data>\Scripts\PowerShell\` | Retired. The old `swft/FORGE Separation` workflow (PITSTOPTASK + this Run Script) is no longer used: AE 22.11 cannot run the PitStop 26.11 separation action list and its output failed in Adobe with error 18. Separation now runs as a local action on this station. |
| `pitstop_gui_check.ps1` | `station\` | Runs PitStop Pro 26.11's "Separate Channels - Preserve Spots" action through the Acrobat GUI on a temp copy of the staged PDF, validates the input is unchanged, and writes `<name>.separations.pdf`. The bridge calls it with `-SkipChecks -SeparateChannels` for the `separation` action. |
| `forge-station.json` | next to `Forge-Process.ps1` | All station settings: local staging roots, python path, prepress script, log folder, CDR converter. The separation checker/splitter entries are retired. |
| `Forge-Prepress.py` | `<custom data>\dat\Gravure\` | The prepress core: scales the artwork to the repeat the order asks for, sets trim / bleed / media boxes, writes the JSON report. |
| `profiles.json` | `<custom data>\dat\Gravure\` | Bleed, trap profile, separation order, `ink_map`, effective resolution floor, per customer / substrate overrides. |
| `forge_bridge.py` | `<custom data>\dat\Gravure\Forge\` | The NAS ↔ engine bridge. Polls the NAS inbox, copies files in, writes the separation source inventory, starts the action's workflow, copies the result back. |
| `forge_separation_check.py` | `<custom data>\dat\Gravure\Forge\` | Read-only PDF colour-space checker for Separation: builds `<pass id>.source.json` before launch and validates the multi-page separation output after the split. `check_pitstop_pdf` validates PitStop's multi-page output (page 1 composite + one page per printing ink, PitStop page order, 0.1 pt box tolerance). Parses object metadata only and never loads stream payloads. |
| `forge_nas_startup.ps1` | next to the bridge | Logon wrapper started by the scheduled task. Waits for the NAS, opens the SMB session with the stored Windows credential, maps X:/Y:/Z:, verifies the inbox/outbox, then starts the bridge. Log: `forge-startup.log`. |
| `forge-bridge.json` | next to the bridge | Bridge settings: NAS roots, local root, engine host, ticket, java, job folder, result timeout, retries, the ERPNext fallback. |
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
| Command | `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\forge_nas_startup.ps1"` |

The command runs the startup wrapper, which in turn starts `forge_bridge.py`
only after the NAS is reachable and authenticated. This matters after a
reboot: the task starts at logon, often before the QNAP SMB service is ready,
and a bridge started too early fails with `WinError 1326` forever.

The wrapper needs a Windows credential stored for the NAS host in the
`Administrator` account (Credential Manager → Windows Credentials →
`192.168.31.15`, user `KGAUTOMATION`). No password is stored in this
repository or in the script. The wrapper opens the SMB session with that
stored credential (`net use \\192.168.31.15\forge_staging`), maps `X:`
(`KGAUTOMATION`, jobs), `Y:` (`forge_staging`) and `Z:` (`container`, worker
credentials), checks the Forge inbox/outbox and logs each step to
`forge-startup.log` in the bridge folder. The bridge itself uses UNC paths;
the drive letters are for people. If the NAS is not ready the wrapper retries
until `-WaitSeconds` (default 600) and does not start the bridge; if the
stored credential is rejected it exits with code 4 and a clear log line.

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
| `reports_dir` | Where the prepress report of every pass is kept (`<local root>\reports`). The worker removes its copy from the staging share, so this is the only place the full record of a run survives. |
| `ae_host` / `ae_ticket` | The engine host and the default workflow to start: `swft/FORGE Process`. |
| `ae_ticket_by_action` | Optional workflow per action code (`separation` → `swft/FORGE Separation`). Any action not listed uses `ae_ticket`; Process stays on `swft/FORGE Process`. |
| `source_inventory_actions` | Actions that need the pre-transform colour-space inventory `<pass id>.source.json` (`separation`). Other actions do not write it. |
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
spec_version                               <- 2
pass_id, action_code, action_label, output_suffix, result_state
job, customer, job_type, sales_order
source_filename, source_sha256, source_size
design_width_mm, design_height_mm        <- the repeat the artwork must reach
repeats, steps, cylinder_diameter_mm, full_width_mm, material_width_mm
circumference_mm, additional_width_mm
panel_width_mm, panel_height_mm          <- the cylinder panel to engrave
no_of_cylinders
separations                                <- one row per cylinder colour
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

The cylinder panel is **`material_width x circumference`**
(`panel_width_mm x panel_height_mm`). `circumference_mm` is
`custom_final_height` of the sales order, or `pi x cylinder_diameter` when
the order leaves it empty. `additional_width_mm` is
`custom_additional_width`, or `full_width - material_width`; the additional
strip is not part of the panel. `no_of_cylinders` and `separations` come from
the sales order (`custom_no_of_cylinders` and the `custom_color_details`
child table):

```
separations = [ {"cylinder": 1, "color": "BLACK", "row": 1}, ... ]
```

Every colour row with a colour name is kept in cylinder order; empty rows are
skipped; `row` is the row number in the sales order. A row with a cylinder
but no colour name, a row with a colour but no cylinder, a cylinder count
that does not match the colour rows, a panel that is not a whole number of
tiles, or a circumference that disagrees with `design_height x steps` or with
`pi x diameter` are all put in `job_checks` and reported, never corrected.
When the order has no colour rows at all the spec says so and the station
keeps the artwork as one page (the single-page flow below).

If the job has no design size the worker stops the pass before anything is
staged, so the operator sees the reason in ERPNext instead of a failure on
the station.

The sales order is read once per pass and the same document feeds the ticket
sidecar and the job spec. The bridge's ERPNext fallback is off: the worker
(version 1.1) writes the complete spec itself.

## What the prepress does

When the job spec carries cylinder colour rows (`separations`) the prepress
builds the **separated cylinder plates** described under "One page per
cylinder" below. Without them (an old spec, or a sales order without colour
rows) it runs the original single-page flow:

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
same name but different content, the pass fails instead. The prepress also
refuses to write when the output path is the source artwork itself.

### Single page, all separations (Ohio GT Vision 3)

The result is **one PDF with one page**, carrying all separations together —
exactly like the artist's CorelDRAW file that the Ohio GT Vision 3 engraves
from. The original source file is never changed.

**Single page.** Every source page produces one output page. All DeviceN and
Separation colour spaces are preserved as-is: the Ohio GT reads the multi-ink
colour groups on the single page and separates them into cylinders internally.
No content is rewritten to a per-plate `/ForgePlate` space, no colour
operators are changed, no images are extracted or blanked. The artwork bytes
pass through untouched except for the page transform (scale + offset) that
places the design at `(safety + bleed)` on the trim box.

**Page boxes:**

```
TrimBox  = target design repeat, at safety + bleed
BleedBox = TrimBox + profiles.bleed_mm on every side
MediaBox = BleedBox + profiles.safety_margin_mm on every side
```

The width is matched exactly to `target_width_mm`; if the scaled height of the
source design box differs from `target_height_mm` by more than 0.5 mm (or its
bleed from `bleed_mm`) the difference is reported as a warning and nothing is
stretched. A source page with `/Rotate` is refused, because laying it out
would change the artwork. A multi-page source is laid out page by page (each
source page gives one output page, in source order) with a warning;
annotations are not copied to the output pages (also reported).

**Order colour -> artwork ink.** The order names the ink (`P 265`,
`P ORANGE 021`, `SP GREEN`, `SP. BLUE`, `BLACK`, ...), the artwork names it
in its own colour spaces (`PANTONE 265 C`, `PANTONE Orange 021 C`, ...).
Matching is case, space and punctuation insensitive. In order:

1. `ink_map` in `profiles.json` (`defaults.ink_map`): an explicit
   order-colour -> artwork-ink entry, normalised the same way. This is where
   shop abbreviations live (`P 265` -> `PANTONE 265 C`, `P ORANGE 021` ->
   `PANTONE Orange 021 C`, `BLACK` -> `Black`, ...).
2. The same name as an artwork ink.
3. A Pantone-style code: `P 265` matches `PANTONE 265 C` (the leading `P`,
   `PANTONE`, trailing `C`/`U` and leading zeros are ignored).

The `Kre Red / Kre Green / Kre Blue / Kre Yellow` inks belong to the approval
job board on the off-page form and `Dimensions and text` is a technical
layer: neither is a printing ink and they are never offered or matched. If a
colour matches nothing, or matches more than one artwork ink, or an `ink_map`
entry points at an ink the artwork does not have, the pass fails before
writing anything with a message that names the order colour, lists the
artwork inks that can be printed and says to add an `ink_map` entry. It
never guesses.

**What is preserved.** Everything from the source is kept on the single page:

- All DeviceN and Separation colour spaces with their original ink names
- All forms, images, tiling patterns, transparency groups
- All optional content groups (`/Properties` and document `/OCProperties`)
- Fonts, graphics states, page `/Group`
- PieceInfo, outline, names, structure tree

**What is added.** The output carries:

- PDF/X-4 output intent with embedded ICC (PSO Coated v3 FOGRA51 by default;
  replace with the shop's characterised profile in `profiles.json`)
- Deterministic XMP metadata (stamp = source artwork mtime, not run time)
- Proper page boxes per the spec above

**White and trap.** Existing trap layers and the `WHITE` ink are kept as
drawn; the prepress does not add, remove or change trapping. It reports the
white ink in the artwork, whether a white cylinder was ordered, a white
underprint layer and the trap layers found; the trap distance stays a profile
parameter.

**Report.** Each `pages[]` entry describes one output page:
`page`, `source_page`, `design_box_source`, `scale`, `source_boxes_mm`,
`output_boxes_mm`, `source_bleed_mm`, `scaled_source_bleed_mm`, and the image,
stroke and text findings of its source page. The top-level `artwork` block
lists the artwork inks found, the plate map (cylinder -> artwork_ink), the
artwork inks that no cylinder prints (`unassigned_artwork_inks`), the
optional content layers, the white and trap findings and the trap distance.
Warnings are raised when an ordered ink is not used in the artwork (the plate
is empty), when the scaled height or the bleed differ from the order/profile,
when the resolution/stroke/text checks could not be measured, for
annotations and for multi-page sources.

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

The findings go into the JSON report of the run. The report is kept on the
station in `<local root>\reports\<pass id>.report.json`, and the short
version of it (the findings as text) is written into the log of the Forge
Pass in ERPNext, so the operator sees it without leaving ERPNext.

### The same input always gives the same output

The output of a pass must not depend on the moment of the run, otherwise a
second run of the same pass would be refused as a different file (the station
never overwrites a result with different content). The stamp in the PDF/X-4
metadata is therefore the date of the **source artwork**, not the date of the
run.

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
  For a separated job the check scales with the number of cylinder plates
  (each plate carries a rewritten copy of the content, so the output can
  grow to about the source size per cylinder). When the disk is too full
  the pass fails with the numbers instead of filling the station up halfway
  through.
- **The separated plates are streamed.** The source PDF is read through a
  file handle (not copied into memory), the page content of a source page is
  decoded once and held for the plate loop, and the rewritten content of
  every plate is compressed streamingly with zlib and released as soon as
  the page is built. The decoded content of a source page is released after
  its last plate. The pypdf writer still holds the encoded streams of the
  output (and the cloned source objects) in memory while the file is
  written, so memory use is roughly the size of the source plus the output.
  The station has 16 GB; a file far beyond that is refused by
  `max_source_mb` or by the free space check instead of taking the station
  down.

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

## The Separation action

`Separation` is a second Forge action on the Files tab (action code
`separation`, suffix `_separation`, result state `Converted`, live row in
`Gravure Settings → Forge → forge_actions`). It no longer runs through the
Automation Engine: AE 22.11 cannot run the PitStop 26.11 separation action
list (`Error 3208: The Action List is not fully understood`) and the old AE
`PITSTOPTASK` output (`Forge Separation.eal`, action 4339 `Convert process
to DeviceN`) failed in Adobe with error 18.

Instead the bridge runs separation as a **local action**: it stages the PDF
locally (exactly as before), then runs `station\pitstop_gui_check.ps1`
`-SkipChecks -SeparateChannels` on the staged copy. The script drives PitStop
Pro 26.11's "Separate Channels - Preserve Spots" action through the Acrobat
GUI (Action Lists panel, Run invoked via UIA `InvokePattern`, PieceInfo dialog
answered with Enter). It writes the separated multi-page PDF into a private
work folder; the bridge then validates it with
`forge_separation_check.py check_pitstop_pdf` and files the result, report and
done marker into the local outbox (delivered to the NAS outbox afterwards).

```
Start -> bridge stages PDF -> pitstop_gui_check.ps1 -SeparateChannels ->
       check_pitstop_pdf -> outbox/<pass id>__<stem>_separation.pdf +
       <pass id>.report.json + <pass id>.done
```

- `pitstop_gui_check.ps1` runs the action on a temp copy (never the input
  PDF), removes non-printing colour pages (`Kre *`, `Dimensions and text`,
  `None`, `All`), and saves `<name>.separations.pdf`. With `-SkipChecks` it
  runs only the separation action. It opens the Action Lists panel and sets
  "Show results" to "Always" automatically. The input PDF is never saved or
  changed; the script verifies SHA-256 before/after.
- Before launching, the bridge writes `<pass id>.source.json` next to the
  local staged PDF (source SHA-256, size, page count, Separation names,
  DeviceN namesets). The checker walks PDF object metadata without reading
  stream payloads, so a large artwork is not loaded into memory.
- `check_pitstop_pdf` validates PitStop's output: page 1 is the full-colour
  composite preserving all source Separation/DeviceN spaces; pages 2..N each
  carry exactly one printing ink in PitStop's own order (not cylinder order);
  page boxes match page 1 within 0.1 pt; every Sales Order colour row's ink
  has its own page; the output differs from the source; no `/ForgePlate`.
- On success the verified multi-page PDF is filed as
  `<pass id>__<source stem>_separation.pdf` under `outbox\separation\` with
  `<pass id>.report.json` (`tool: forge-separation`, action `separation`) and
  `<pass id>.done`; failures write `<pass id>.error`. The report is archived
  by the bridge into `reports_dir`. The bridge removes `<pass id>.source.json`
  with the pass's other local staging files.
- The old `Forge-Separation.ps1` / `forge_separation_split.py` / AE
  `PITSTOPTASK` path is retired and must not be re-introduced. PitStop's
  valid reference output is page 1 composite + one page per printing ink in
  PitStop order (Cyan, Magenta, Yellow, Black, then spot inks); it is not
  cylinder order and page boxes differ by ~0.003 pt, which the old checker
  rejected — hence `check_pitstop_pdf` with 0.1 pt tolerance.
- The worker never sends a source file to the station for editing; only the
  staged copy is transformed. The original artwork is never moved, modified
  or deleted, and the worker saves the result next to the source as
  `<source stem>_separation.pdf` and records `Converted` on the file row.

The bridge waits for the station `.done` / `.error` marker for
`action_timeout` (the local action's `separation_timeout_seconds`, default
7200 s / 2 hours) before treating a pass as failed, so a long separation is
not relaunched while it is still running. `max_attempts` limits how often a
task is launched for the same pass. A bridge restart while a local action is
running stops the leftover process and retries immediately.

`ae\build_separation_workflow.py` and the `swft/FORGE Separation` ticket are
kept in the repo for reference but are not used by live separation passes.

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
  the prepress report. The plate order of a separated job follows the
  cylinder numbers of the sales order, not the profile order.
- The separated output is verified structurally (every colour operator,
  form, pattern and image on each page uses only that page's Separation ink,
  the boxes and the tile layout are checked); opening it in ArtPro+ 26.03 by
  the operator is the remaining confirmation. There is no rasteriser on the
  station to render it independently.
- The total ink coverage, the dot gain, the overprint and the registration of
  the separations are not measured: that needs a rasteriser, which is not on
  the station.
- The artwork found in the test job does not have the aspect ratio of the
  design repeat. The prepress reports that instead of distorting the file.
