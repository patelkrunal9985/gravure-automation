# gravure_worker + folder_rule — deployment steps

Two files, one container, done. No tunnel, no open port, no new Python packages.

---

## Step 0 — what goes where (read once)

| Value | Lives in | Why |
|---|---|---|
| ERP URL, API key, API secret | `worker.env` on the NAS (one small file) | the worker cannot log in without them |
| NAS root, poll interval, AE, Navigator | ERPNext → **Gravure Settings** | change once, applies everywhere, no restart |

Only one thing has to be true for the path side: the container must see the
`KGAUTOMATION` shared folder mounted at `/share/KGAUTOMATION`.

---

## Step 1 — put three files on the NAS

You need exactly these, all in **one folder**:

| File | From this repo | Purpose |
|---|---|---|
| `gravure_worker.py` | `worker/gravure_worker.py` | the program |
| `folder_rule.py` | `worker/folder_rule.py` | naming rule it imports |
| `worker.env` | `worker/worker.env` | the 3 login values |

`worker.env` is generated for you by `make_worker_env.bat` in the repo root — it
checks the key against the live site before writing, so a typo cannot reach the
NAS. It is already gitignored.

### 1.1 Get the API key (skip if reusing the current one)

ERPNext → search **User** → open `graphics.api@kreativgravures.com` → scroll to
**Settings → API Access** → **Generate Keys**. Copy the **API Secret** when it
appears (it is shown once). The API Key sits above it.

> If you keep the current key, skip to 1.2 and press Enter at every prompt.

### 1.2 Build `worker.env` on this laptop

Double-click **`make_worker_env.bat`** in the repo root. It asks three questions:

```
ERP URL    [https://krunal.kreativgravures.com]  -> press Enter
API key    [d56*********10e]                     -> paste the key, or Enter
API secret [set — press Enter to keep]           -> paste the secret, or Enter
```

It then prints `Checking with the live site ... OK` and
`logged in as: graphics.api@kreativgravures.com`. If it prints **FAILED**, it
writes nothing and tells you why — fix the value and run it again.

Result: `worker\worker.env`, which looks like

```
ERPNEXT_URL=https://krunal.kreativgravures.com
ERPNEXT_API_KEY=...
ERPNEXT_API_SECRET=...
```

### 1.3 Open the folder you already made

You already created this one and uploaded the two `.py` files into it:

```
/share/Container/gravure-worker
```

In File Station that is the shared folder **`Container`** → subfolder
**`gravure-worker`**. Keep using it. Nothing has to move.

> **The folder name and the container name do not have to match.** The worker
> runs in whichever container you point at this folder. `gravure-worker` is just
> where the files live.

### 1.4 Overwrite the two `.py` files and add `worker.env`

The copies already on the NAS are **older than what this repo now contains** —
they predate the `worker.env` support, the response unwrapping fix and the poll
interval coming from Gravure Settings. Upload all three again; File Station will
ask before overwriting, which is what you want.

1. Click **Upload** (or drag the files straight into the right-hand pane)
2. Go to `C:\Users\patel\OneDrive\Desktop\Projects\graphics\worker`
3. Select **all three**: `gravure_worker.py`, `folder_rule.py`, `worker.env`
4. If asked about existing files, choose **Overwrite**
5. Wait for the progress bars to finish

If File Station refuses `worker.env` because of the extension, upload it as
`worker.env.txt`, then right-click it on the NAS → **Rename** → remove the
`.txt`. The name must end up exactly `worker.env`.

### 1.5 Confirm the three files are really there

The right-hand pane must show these three, all with today's time:

| File | Size | Note |
|---|---|---|
| `gravure_worker.py` | 21,172 bytes | must be the new copy — an old one is ~19 KB and will not read `worker.env` |
| `folder_rule.py` | 4,758 bytes | |
| `worker.env` | ~380 bytes | text file, **not** `worker.env.txt` |

Any other file that is already there (`main.py`, an old `Dockerfile`, whatever)
can stay. Nothing runs unless the container command names it.

Two silent killers:

- **`worker.env.txt`** — Windows hides extensions. Open **View → Show file
  extensions** and re-read the name.
- **`.py.txt`** — same trap. If it happened, rename it on the NAS.

### 1.6 The host path for the volume mapping

```
/share/Container/gravure-worker
```

That is the left-hand side of the first volume in Step 3. If Container Station
offers a **browse** button, use it and let it fill the path in — that is the
authoritative value.

> No `pip install` step. Both `.py` files use only the Python standard library.

---

## Step 2 — fill Gravure Settings in ERPNext

No container needed yet. Open ERPNext → sidebar **Gravure Settings**. This page
is the single place for everything the worker and the prepress tools need. The
worker re-reads it on every poll, so edits apply without restarting anything.

| Section | Field | What goes in |
|---|---|---|
| ERP | ERP URL | auto-filled with the site URL |
| NAS | NAS root | `/share/KGAUTOMATION` |
| NAS | Allowed root name | `KGAUTOMATION` |
| Worker | Worker enabled | ticked |
| Worker | Poll interval (seconds) | 15 |
| Esko Automation Engine | AE enabled, AE host, AE API URL, AE API user, AE API password, AE ticket, AE hot folder, AE result folder, SmartNames | fill when known — leave the section unticked until then |
| Navigator | Navigator enabled, Navigator hot folder, Navigator host | fill when known |
| Shop rules | Shop rules verified by the plant | leave unticked until the plant confirms the rules |

Worker status fields (version, host, last seen, last error) are written by the
worker itself — never type into them.

> If NAS root is left blank the worker refuses to start and says so in the log.

---

## Step 3 — point the container at the files

### Option A — reuse the existing `gravure-agent` container

Use this if Container Station offers **Edit** on the container (the `⋮` menu, or
**Settings** while it is stopped).

1. **Stop** `gravure-agent`
2. Open its **Settings / Edit**
3. **Image** — must be a Python image, e.g. `python:3.12-slim`. If it is a custom
   image, change it to `python:3.12-slim`
4. **Command** — set to exactly:
   ```
   python -u /app/gravure_worker.py
   ```
5. **Volume / Shared folder** — two mappings:
   | Host path on NAS | Container path | Mode |
   |---|---|---|
   | `/share/Container/gravure-worker` | `/app` | read-only |
   | `/share/KGAUTOMATION` | `/share/KGAUTOMATION` | read/write |
6. **Environment** — only these two; the login values come from `worker.env`:
   ```
   PYTHONUNBUFFERED=1
   PYTHONDONTWRITEBYTECODE=1
   ```
7. **Apply / Recreate**, then **Start**

The container keeps the name `gravure-agent`. Nothing new is created, and you can
stop the `cloudflared` tunnel for it afterwards — the worker does not need it.

### Option B — Container Station → Applications

Only if Option A is not available in your Container Station version.

1. **Applications** → **Create** → **Create Application**
2. Open `worker/docker-compose.yml`, replace the two marked values, paste all of it
3. **Create**, then **Start**

Both options run the identical code. A and B differ only in how the container is
described, not in behaviour.

---

## Step 4 — confirm it started

Container Station → the container → **Logs**. Within a few seconds:

```
worker 1.1 started · root=/share/KGAUTOMATION (Gravure Settings) · poll=15s · LIVE
```

If the first line is `CONFIG ERROR: ...`, the message names the exact problem —
fix that value and restart. Common ones:

| Message | Fix |
|---|---|
| `missing required environment variable: ERPNEXT_API_KEY` | `worker.env` is missing, misnamed (`worker.env.txt`), or not in the same folder as the `.py` files |
| `Refusing to write: output root '...' must be a folder named 'KGAUTOMATION'` | the right-hand side of the volume is not `/share/KGAUTOMATION` |
| `Gravure Settings has no NAS root` | Step 2 — fill **NAS root** |
| `cannot reach https://...` | the NAS has no outbound HTTPS/DNS |
| `HTTP 401` | the key in `worker.env` is stale — re-run `make_worker_env.bat` and re-upload the file |

### Optional but recommended: self-test

Container Station → container → **Terminal / Console**, then:

```sh
python -u /app/gravure_worker.py --check
```

Expected:

```
config file loaded: /app/worker.env (3 values; real env vars win)
ERPNext      : https://krunal.kreativgravures.com
Authenticated: graphics.api@kreativgravures.com

Gravure Settings (19 values)
  nas_root               = '/share/KGAUTOMATION'
  worker_poll_seconds    = 15
...
Resolved
  output root : /share/KGAUTOMATION  (Gravure Settings)
  poll        : 15s
  enabled     : True
  writable    : True

Pending jobs: 1
  - KG2627070268  customer='YASHRAJ GRAPHICS'  state=Draft
```

`--check` writes nothing, neither to disk nor to ERPNext. `writable: False` means
the container cannot create folders there — fix the share's permissions or the
volume mapping before going further.

---

## Step 5 — prove it works

You already have `KG2627070268` sitting in `Draft`. Do nothing — just wait 15
seconds, then reload it in ERPNext.

| Where | Expected |
|---|---|
| Gravure Job → **Job folder path** | `/share/KGAUTOMATION/2627/July/YASHRAJ GRAPHICS/KG2627070268` |
| **Stages** tab | one row: `Folder creation` · `AUTO` · `DONE` |
| Workflow state | `Draft` → **`Folders Created`** |
| NAS → File Station | `KGAUTOMATION/2627/July/YASHRAJ GRAPHICS/KG2627070268/` containing `Artpro Approved`, `Kreativ Files`, `Customer Files`, `JPG` |

All four are filled by the worker. Nothing is clicked.

---

## Step 6 — who is allowed to create jobs

The workflow transition is allowed to role **Gravure Intake**, and the worker's
API user now holds that role, so the state advances on its own.

For your staff, each person who should create jobs needs one Gravure role:
ERPNext → **User** → open the user → **Roles** → **Add Row** → `Gravure Intake` →
Save. `Gravure Viewer` exists for read-only access and cannot create, edit or
delete anything.

Anyone with such a role can use the jobs from any laptop, any browser:

```
https://krunal.kreativgravures.com/desk/gravures-custom/gravure-job
```

The manual button still exists: a user holding `Gravure Intake` sees **Create
Folders** once the path is real. It is not needed — the worker already did it.

---

## What the worker will never do

- write outside the folder named `KGAUTOMATION`
- delete or rename anything
- invent a customer name — a job with no customer is skipped and marked `BLOCKED`
- write a path into ERPNext before the folder exists on disk

---

## Everyday operation

| Task | How |
|---|---|
| See activity | Container Station → container → Logs |
| Stop | Container Station → container → Stop |
| Change the API key | re-run `make_worker_env.bat`, upload the new `worker.env`, restart the container |
| Update code | replace the two `.py` files in `/share/Container/gravure-worker`, restart the container |
| Change poll rate | edit **Poll interval** in Gravure Settings — no restart needed |
| Debug one job only | `python -u /app/gravure_worker.py --once --only KG2627070268` |
| Dry run (writes nothing) | `python -u /app/gravure_worker.py --dry-run` |

The container restarts by itself after a NAS reboot if `restart: unless-stopped`
is set (Option B sets it; check the same box in Option A).

---

## Step 7 — Artwork upload + one-click folder open (new in v1.2)

### 7.1 What it does

| Actor | Action | What happens |
|---|---|---|
| Operator (Intake / CS) | opens a job at `Folders Created` → **Files** tab | sees the upload panel |
| | picks **Customer**, drops PDF/AI/CDR/ZIP | files uploaded **private** to ERPNext |
| | | `Gravure File` rows created with `state = Pending` |
| Worker (every 15 s) | picks up `Pending` rows | downloads each file, writes into the correct NAS subfolder |
| | | verifies SHA-256 on disk, marks row `Received`, deletes the ERP copy |
| | | appends a `Receive artwork / AUTO / DONE` stage row |
| Operator | clicks **📁 Open folder** | Windows Explorer opens at the exact folder (`gravure:` protocol) |

### 7.2 One-time setup per laptop

1. Copy `worker/gravure-open-folder-installer.bat` to the laptop.
2. Double-click it. It installs for the current user; no administrator password and no Python are needed.
3. Done. The **Open folder** button in ERPNext now opens Explorer at the folder.

> The installer writes the opener to `%LOCALAPPDATA%\Gravure\gravure-open-folder.ps1`,
> the NAS roots to `%LOCALAPPDATA%\Gravure\open-folder.json`, and registers
> `HKCU\Software\Classes\gravure` (replacing any older handler).
> Default roots, tried in order: `\\192.168.31.15\KGAUTOMATION`, then `\\KREATIV\KGAUTOMATION`.
> Different NAS host: run `gravure-open-folder-installer.bat -Roots \\HOST\KGAUTOMATION`
> from a command prompt, or edit `open-folder.json`.
> Uninstall: run `gravure-open-folder-installer.bat -Uninstall`.

### 7.3 Required ERPNext settings

In **Gravure Settings**, fill:

| Field | Value |
|---|---|
| **NAS root as Windows sees it** | `\\KREATIV\KGAUTOMATION` (the UNC path Windows sees) |
| **File upload enabled** | ✅ ticked |

The **NAS root** field (Linux path `/share/KGAUTOMATION`) is still used by the
worker for writing. **NAS root as Windows sees it** is only used to build the
`gravure:` link — leave it blank and the button is withheld rather than guessed.

### 7.4 Roles

The upload panel is visible to any user who can **write** the Gravure Job
(roles `Gravure Intake` and `Gravure CS`). The `files` child table is read-only
on the form — rows are created only by the panel and the worker, never typed.

### 7.5 Deploy the updated worker

The new worker code is `worker/gravure_worker.py` (version 1.2). To deploy:

1. On the NAS, overwrite the two files in `/share/Container/gravure-worker/`:
   - `gravure_worker.py`
   - `folder_rule.py` (unchanged, but keep it in sync)
2. Restart the `gravure-agent` (or `gravure-worker`) container.
3. Check the logs for:
   ```
   worker 1.2 started · root=/share/KGAUTOMATION ... · LIVE
   ```

### 7.6 Test it end-to-end

1. Open a job at `Folders Created` (e.g. `KG2627070268`).
2. Click the **Files** tab → the panel appears.
3. Drop a small test file (e.g. a 1-page PDF).
4. Wait ~15 seconds, reload the job.
5. The file row shows `state = Received`, `full_path` filled, `sha256` filled.
6. Click **📁 Open folder** → Explorer opens at the exact folder.

If step 6 does nothing, the `.reg` file was not imported on that laptop, or
Python is not on PATH. Import it and try again.

---

## 8. NAS pull — show files dropped in by hand (worker 1.3 / 1.4)

Worker 1.3 added a **read-only** NAS scan. Files put straight into a job's
folders appear in the Files table with `state = Manual`. The worker never
writes, renames or deletes anything on the NAS during a scan — the only write
is a row in the job's Files table.

Worker 1.4 extends it to every fixed folder and maps the Artpro role:

| Folder on the NAS | Role stored on the row |
|---|---|
| `Customer Files` | `Customer` |
| `Kreativ Files` | `Kreativ` |
| `JPG` | `JPG` |
| `Artpro Approved` | `Artpro JPG` |

The folder keeps its existing name `Artpro Approved`; only the role shown in
ERPNext is called `Artpro JPG`. `XML` is no longer a role or scanned folder.

### 8.1 Deploy (worker 1.4)

1. Overwrite `/share/Container/gravure-worker/gravure_worker.py` **and**
   `/share/Container/gravure-worker/folder_rule.py` with the new version
   (`JPG` was added to the folder list in `folder_rule.py`).
2. Restart the `gravure-agent` container.
3. Logs should show:
   ```
   worker 1.4 started ... LIVE
   ```
4. One time only — add the missing `JPG` folder to job folders that already
   exist (dry run first):
   ```
   python -u /app/gravure_worker.py --repair-dirs --dry-run
   python -u /app/gravure_worker.py --repair-dirs
   ```
   It creates **only** missing subfolders inside existing job folders under
   `KGAUTOMATION` and logs each one. It never writes, renames or deletes a file.
5. When a scan finds new files:
   ```
   OK    KG...: +1 Manual file(s) from NAS
             Customer Files/<name> (<bytes> bytes)
   ```

### 8.2 Settings (Gravure Settings → NAS)

- **Pull files from NAS** = on
- **NAS scan interval (seconds)** = 60 (minimum 15)

### 8.3 Controls

- The worker scans on the interval automatically.
- **⟳ Refresh Now** on the job sets a hidden `scan_requested` flag; the worker
  scans that job on its next poll, writes any Manual rows, and clears the flag.
  The existing 10-second auto-refresh then reloads the form.

### 8.4 Notes

- Dedupe is by `full_path` and `sha256`, so re-scans never duplicate a row.
- A file whose name matches an in-flight upload (`Pending`/`Failed`) is skipped.
- Leftover temp files (`*.part-*`) from an interrupted write are skipped.
- Manual rows record `uploaded_by = UNKNOWN` and the file's **modified time**
  (not an upload time) — the truth is not invented.
- **Files Received automatically:** the first file that reaches the NAS — a
  verified upload or the first Manual row from a scan — moves a job from
  `Folders Created` to `Files Received`. A job already further along is never
  moved back.

### 8.5 Missing files (worker 1.7)

A NAS scan is still read-only and never deletes an ERP row. Instead, when an
active row's file is gone from its job folder:

- The first scan records an error marker but keeps the row's state.
- If the file is still absent on the next scan, the row becomes
  `state = Missing` with an error note showing the path, previous state and
  first-absent time; a `File missing` stage (`BLOCKED`) is added to the job.
- If the file comes back before confirmation, the marker is cleared. A
  `Missing` row whose file reappears is restored to its previous state.
- `Pending`, `Failed` and `Superseded` rows are ignored, and no row is marked
  `Missing` if the job folder itself cannot be read.
- `Missing` rows cannot be queued for Forge (the forge worker also refuses
  them). The row stays in the Files table for audit; it is never deleted.

Gravure File `state` options therefore include `Superseded` and `Missing`.
Deploying this change requires overwriting `gravure_worker.py` and
`gravure_forge.py` in `/share/Container/gravure-worker/` and restarting the
worker and forge containers.

## 9. Uploads: same name = overwrite (worker 1.4)

An upload whose file name already exists in the target folder **replaces it in
place** (no `_v2` / `_v3` copies). The write goes to a temp file in the same
folder and is moved into place with `os.replace()`, then re-hashed.

- The replaced bytes are **not kept**. The audit trail records the old SHA-256,
  size and modified time in the new row's **note** and in the stage log.
- The older Gravure File row is kept, marked `state = Superseded`; on the Files
  tab it sits behind **Show history**.
- `version` on the row is the write generation for that path (1, 2, 3 …).
- Identical content is not rewritten at all (the row notes which file matched).
- The upload panel asks for confirmation before replacing an existing file.


