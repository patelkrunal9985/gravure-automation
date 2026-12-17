# Gravure worker — QNAP setup

Creates the real job folder on the NAS for every Gravure Job that ERPNext is
holding at intake, writes the true path back into ERPNext, and advances the
workflow.

```
ERPNext (cloud)  <--- HTTPS out ---  worker (Container Station on the QNAP)
                                          |
                                          +--> writes the folder tree on the NAS
```

No inbound port. No Cloudflare tunnel needed for this. No VPN. Nothing on the
NAS is exposed to the internet, and the worker never listens on a port at all.

## What it does, precisely

For each Gravure Job whose state is `Draft` and whose **Job folder path** is
empty, once every `worker_poll_seconds` (from Gravure Settings):

1. builds the path from the Sales Order number and customer name
2. creates the folder and its four subfolders on the NAS
3. writes that real path into **Job folder path**
4. appends a `Folder creation` stage row marked `AUTO / DONE`
5. tries to move the workflow to `Folders Created`

## What it never does

- never deletes or renames anything
- never writes outside the folder named `KGAUTOMATION`
- never invents a customer name — a job with no customer is skipped and marked
  `BLOCKED`, not guessed
- never writes the path into ERP before the folder exists on disk
- refuses to start at all if the configured root's last folder is not
  `KGAUTOMATION`

---

## Before you start

Run **\make_worker_env.bat\** in the repo root once. It asks for the ERP URL and
the API key/secret, checks them against the live site, and writes
\worker/worker.env\. It writes nothing if the key does not work.

---

## Deployment

The full procedure lives in **[DEPLOY.md](DEPLOY.md)** — follow that. In
summary, three files go into one folder on the NAS:

```
/share/Container/gravure-worker/
    gravure_worker.py
    folder_rule.py
    worker.env
```

and the container is pointed at them:

| Container setting | Value |
|---|---|
| Image | `python:3.12-slim` |
| Command | `python -u /app/gravure_worker.py` |
| Volume 1 | `/share/Container/gravure-worker` → `/app` (read-only) |
| Volume 2 | `/share/KGAUTOMATION` → `/share/KGAUTOMATION` (read/write) |
| Env | `PYTHONUNBUFFERED=1`, `PYTHONDONTWRITEBYTECODE=1` |

Everything else — NAS root, poll interval, Forge — is read from **Gravure
Settings** in ERPNext on every poll, so it can be changed without touching the
container. The Forge execution loop is documented separately in
[FORGE_CONNECTION.md](FORGE_CONNECTION.md).

Do **not** change the right-hand sides (`/app`, `/share/KGAUTOMATION`). The
worker refuses to run if the last folder is not `KGAUTOMATION` — that guard is
what stops it ever touching live production folders.

---

## Confirm it started

Container Station → the `gravure-agent` container → **Logs**. You should see:

```
worker 1.1 started · root=/share/KGAUTOMATION (Gravure Settings) · poll=15s · LIVE
```

If instead you see `CONFIG ERROR: ...`, the message names the exact problem —
read it, fix that value, restart the container.

## Prove it end to end

1. In ERPNext, open **Gravure Job** → **Add Gravure Job**
2. Pick a Sales Order, save it (state `Draft`, path empty)
3. Wait up to 30 seconds, then reload the record

Expected, all at once:

| Field | Expected |
|---|---|
| Job folder path | `/share/KGAUTOMATION/2627/July/<CUSTOMER>/<SO>` |
| Stages tab | one row: `Folder creation`, `AUTO`, `DONE` |
| Workflow state | `Folders Created` — see the note below |
| On the NAS | the folder exists with `Artpro Approved`, `Kreativ Files`, `Customer Files`, `JPG` |

### The workflow advances itself

The transition \Create Folders\ is allowed to role **Gravure Intake**. The API
user now holds that role, so the worker completes the last step on its own.

## Everyday operation

| Task | How |
|---|---|
| See what it is doing | Container Station → gravure-agent → Logs |
| Stop it | Container Station → gravure-agent → Stop |
| Update the code | replace the `.py` files on the NAS, then Restart |
| Change the poll rate | edit **Poll interval** in Gravure Settings — no restart needed |

The container is set to `restart: unless-stopped`, so it comes back by itself
after a NAS reboot.

## Troubleshooting

| Log line | Meaning | Fix |
|---|---|---|
| `CONFIG ERROR: missing required environment variable` | a compose value is blank | fill it in |
| `Refusing to write: output root ... must be a folder named 'KGAUTOMATION'` | the volume's right-hand side was changed | set it back to `/share/KGAUTOMATION` |
| `cannot reach https://...` | the NAS has no outbound HTTPS | check the NAS internet access / DNS |
| `HTTP 401` | key or secret wrong | regenerate the keys, update compose |
| `Permission denied` writing the folder | container user cannot write the share | see the note in `Dockerfile`, or check the share's permissions for the container user |
| `BLOCKED ... Customer is empty` | the Sales Order has no customer name | fix the Sales Order; the worker will not guess |

## Testing without the NAS

From this repo on any machine with Python 3.9+:

```powershell
cd worker
$env:ERPNEXT_URL="https://krunal.kreativgravures.com"
$env:ERPNEXT_API_KEY="..."
$env:ERPNEXT_API_SECRET="..."
$env:OUTPUT_ROOT="C:\temp\KGAUTOMATION"
python gravure_worker.py --check     # connectivity + pending jobs, writes nothing
python gravure_worker.py --dry-run   # prints the exact paths it would create
```

`--check` and `--dry-run` never write to disk or to ERPNext.
