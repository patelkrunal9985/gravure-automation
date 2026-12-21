# Cutover Task: Artwork Upload + Single-Click Folder Open

## Purpose
Deploy the complete artwork upload pipeline (browser → ERPNext → NAS worker → verified copy) and the Windows `gravure:` protocol handler so any laptop can open the exact job folder with one click.

---

## Prerequisites (already done)

- [x] `Gravure File` child table: 8 new fields (`subfolder`, `uploaded_by`, `uploaded_on`, `erp_file`, `attempts`, `error`, `state` gained `Pending`)
- [x] `Gravure Settings`: `nas_smb_root`, `file_upload_enabled`
- [x] Worker v1.2 code: `worker/gravure_worker.py`, `folder_rule.py`
- [x] Client Script "Gravure Job Artwork Upload" (renders on Files tab)
- [x] `files` grid set `read_only = 1`
- [x] Folder opener installer: `worker/gravure-open-folder-installer.bat` (one double-click per laptop, no admin rights)

---

## Cutover Steps (run in order)

### 1. Update the NAS worker code
**On the NAS (File Station → Container/gravure-worker):**

| File | Action |
|---|---|
| `gravure_worker.py` | Overwrite with repo version (v1.2, ~24 KB) |
| `folder_rule.py` | Overwrite (unchanged, keep in sync) |

> The container mounts this folder at `/app` read-only. Overwriting the files is enough; no pip install.

### 2. Restart the worker container
**Container Station → gravure-agent (or gravure-worker) → Stop → Start**

Wait for log line:
```
worker 1.2 started · root=/share/KGAUTOMATION (Gravure Settings) · poll=15s · LIVE
```

### 3. Verify the worker picks up pending files
**ERPNext → Gravure Job KG2627070268 → Files tab**

| Before restart | After ~15 s |
|---|---|
| `test-upload.txt` state = `Pending` | state = `Received` |
| `full_path` empty | `full_path` = `/share/.../Customer Files/test-upload.txt` |
| `sha256` empty | `sha256` = `<64-char hash>` |
| no stage row | new row: `Receive artwork` · `AUTO` · `DONE` |

### 4. Fill ERPNext settings (if not already)
**Gravure Settings:**

| Field | Value |
|---|---|
| **NAS root as Windows sees it** | `\\KREATIV\KGAUTOMATION` |
| **File upload enabled** | ✅ ticked |

> The Linux path `/share/KGAUTOMATION` (NAS root) is already set and used by the worker. The Windows UNC path is only for the "Open folder" link.

### 5. Install the folder opener on every laptop
**File to deploy:** `worker/gravure-open-folder-installer.bat` (in this repo, self-contained)

**Per laptop (one-time):**
1. Copy `gravure-open-folder-installer.bat` to the laptop (USB, email, Teams, shared drive).
2. Double-click it. It installs for the current user — no administrator password, no Python, no other file to copy.
3. Done. The `gravure:` protocol is registered and the **Open folder** button opens Explorer.

> What it does:
> - writes the opener script to `%LOCALAPPDATA%\Gravure\gravure-open-folder.ps1`
> - writes the NAS roots to `%LOCALAPPDATA%\Gravure\open-folder.json`
> - registers `HKCU\Software\Classes\gravure` (replaces any older `gravure:` handler)
>
> NAS roots are tried in order; the defaults are `\\192.168.31.15\KGAUTOMATION`, then `\\KREATIV\KGAUTOMATION`.
> If the exact job folder is missing the opener falls back to the nearest existing parent folder.
> Different NAS host: run `gravure-open-folder-installer.bat -Roots \\HOST\KGAUTOMATION` from a command prompt, or edit `open-folder.json`.
> Remove it later: run `gravure-open-folder-installer.bat -Uninstall`.

### 6. End-to-end smoke test
**On a laptop that has the folder opener installed:**

1. Open ERPNext → `KG2627070268` → **Files** tab.
2. Drop a small test file (e.g. `smoke-test.pdf`) as **Customer**.
3. Wait ~15 seconds, reload the job.
4. Row shows `Received`, `full_path` filled, `sha256` filled.
5. Click **📁 Open folder** → Windows Explorer opens at:
   ```
   \\KREATIV\KGAUTOMATION\2627\July\YASHRAJ GRAPHICS\KG2627070268\Customer Files
   ```

### 7. Assign upload roles to staff
**ERPNext → User → Roles → Add Row:**

| Role | Who gets it |
|---|---|
| `Gravure Intake` | People who receive artwork from customers |
| `Gravure CS` | Customer service who forward artwork |

> The raw `files` child table is hidden on the form — rows are created only by the panel and the worker. The Files tab shows four tables, one per NAS folder (`Customer Files`, `Kreativ Files`, `JPG`, `Artpro JPG` → folder `Artpro Approved`), plus an "Unfiled" block if a row has an unknown sub-folder.

### 7b. Worker 1.4 checks (after deploying the new worker to the NAS)

- Upload as **JPG** → row `Received`, file appears in `<job>/JPG/`, job moves to `Files Received`.
- Upload the same name with different content → confirm prompt → same file replaced, no `_v2`, old row under **Show history** (`Superseded`).
- Upload identical content → not rewritten, row note says "Identical content".
- Drop a file by hand into `JPG/` → **⟳ Refresh Now** → Manual row in the JPG table; job moves to `Files Received` if it was at `Folders Created`.
- Existing job folders get `JPG/` via `python -u /app/gravure_worker.py --repair-dirs` (run once, dry-run first).

### 8. Add DocPerm for `Gravure File` (required for worker API access)

The worker accesses `Gravure File` directly via API (not through `Gravure Job`), so it needs explicit DocPerm entries. Run this once via the script or manually in ERPNext:

**Script:** `scripts/add_gravure_file_perms.py --apply`

| Role | Read | Write | Create | Delete |
|---|---|---|---|---|
| `Gravure Worker` | ✅ | ✅ | ✅ | ❌ |
| `Gravure Intake` | ✅ | ✅ | ✅ | ❌ |
| `Gravure CS` | ✅ | ✅ | ✅ | ❌ |
| `Gravure Prepress` | ✅ | ✅ | ✅ | ❌ |
| `Gravure QC` | ✅ | ✅ | ✅ | ❌ |
| `Gravure Viewer` | ✅ | ❌ | ❌ | ❌ |
| `System Manager` | ✅ | ✅ | ✅ | ✅ |

> The API user (`graphics.api@kreativgravures.com`) holds `Gravure Worker` and `System Manager`, giving it full access to process pending files.

---

## Rollback Plan

| If | Action |
|---|---|
| Worker fails to start | Check Container Station logs → fix `worker.env` or NAS root → restart |
| Upload panel doesn't appear | Confirm `file_upload_enabled = 1` in Gravure Settings; hard-refresh browser (Ctrl+F5) |
| "Open folder" does nothing | Run `gravure-open-folder-installer.bat` again on that laptop; allow `gravure:` links when the browser asks once; confirm a NAS root opens in Explorer |
| Hash mismatch / file not on NAS | Worker logs the error, marks row `Failed`, keeps ERP copy — investigate NAS permissions / disk space |
| Need to disable uploads globally | Untick **File upload enabled** in Gravure Settings — panel disappears instantly, no code change |

---

## Files in This Repo (for the cutover package)

```
worker/
  gravure_worker.py          ← deploy to NAS /app
  folder_rule.py             ← deploy to NAS /app
  gravure_upload_panel.js    ← already live as Client Script
  gravure-open-folder-installer.bat  ← distribute to every laptop (generated; rebuild with scripts/build_open_folder_installer.py)
  gravure-open-folder.ps1            ← opener source (embedded in the .bat)
  gravure-open-folder-install.ps1    ← installer source (embedded in the .bat)
  DEPLOY.md                  ← full docs including Step 7
```

---

## Sign-off

| Step | Done? | By | Notes |
|---|---|---|---|
| 1. NAS worker code updated | ☐ |  |  |
| 2. Container restarted, v1.2 logged | ☐ |  |  |
| 3. Pending file picked up, stage row written | ☐ |  |  |
| 4. Gravure Settings: nas_smb_root + file_upload_enabled | ☐ |  |  |
| 5. Folder opener installed on test laptop | ☐ |  |  |
| 6. Smoke test: upload → Received → Open folder works | ☐ |  |  |
| 7. Staff roles assigned (Gravure Intake, Gravure CS) | ☐ |  |  |
| 8. DocPerm for Gravure File applied | ☐ |  |  |

---

**Cutover owner:** ________________  
**Date:** ________________