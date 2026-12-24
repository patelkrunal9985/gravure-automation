# Direct-to-NAS artwork upload over Tailscale

Replaces the old slow path:

```
OLD: browser -> ERP upload_file -> ERP private copy -> worker downloads -> NAS -> worker deletes ERP copy
NEW: browser -> https://gravure-upload.<tailnet>.ts.net/upload -> NAS (direct, atomic write)
```

- Same Gravure Job Files tab and dropzone.
- Works from anywhere a laptop is connected to the tailnet (office LAN goes direct
  at LAN speed; customer sites go over the internet at the laptop's upload speed).
- No ERP copy, no worker download/delete, no Cloudflare request-size limit.
- Size cap: 1000 MB (configurable via `MAX_UPLOAD_MB` on the `gravure-upload` container).

## How the ticket works (no new ERP fields / DocType needed)

1. The panel (logged-in ERP user) inserts a `Gravure File` row with
   `state='Pending'` and `note='gravure-upload-v1|<32-hex nonce>|<unix expiry>'`.
2. The browser POSTs the raw file to the NAS upload service with headers
   `X-Gravure-Job`, `X-Gravure-Row`, `X-Gravure-Token`.
3. The service validates the row against ERP (still Pending, nonce matches,
   ticket < 30 min old, role/subfolder valid, `job_folder` inside `KGAUTOMATION`),
   streams to `.<name>.part-xxxx`, hashes, renames atomically, updates the row to
   `Received` (full_path, size, sha256, version, uploaded_by = ticket owner),
   supersedes older rows for the same path, appends the stage row, and advances
   `Folders Created -> Files Received` on the first file.
4. `uploaded_by` is the ERP user who created the ticket (`owner` of the row),
   not something the browser can spoof.

## One-time Tailscale setup

### 1. Tailnet admin console (DNS + ACL + keys)

- **DNS → MagicDNS**: on.
- **DNS → HTTPS Certificates**: on (lets `tailscale serve` get a valid cert for
  `gravure-upload.<tailnet>.ts.net`).
- **Access Controls**: add tags/grants so uploader laptops can reach ONLY the
  upload service on the NAS:

```json
{
  "tagOwners": {
    "tag:gravure-nas": ["autogroup:admin"],
    "tag:gravure-uploader": ["autogroup:admin"]
  },
  "grants": [
    {
      "src": ["tag:gravure-uploader"],
      "dst": ["tag:gravure-nas"],
      "ip": ["tcp:443"]
    }
  ]
}
```

(Merge into your existing policy — do not replace unrelated rules.)

- **Settings → Keys**: create an auth key with tag `tag:gravure-nas` for the NAS.
  Create an auth key with tag `tag:gravure-uploader` for user laptops (or invite
  users individually and apply the tag in the policy). Do not put keys in git.

### 2. QNAP files

Copy into `/share/Container/gravure-worker/`:
- `gravure_upload_server.py` (new)
- `gravure_worker.py` (updated 1.5 — old ERP-copy pickup/download code removed)
- `folder_rule.py` (unchanged)

Create:
```
/share/Container/gravure-tailscale/state/        (empty directory)
/share/Container/gravure-tailscale/serve.json    (copy of worker/tailscale-serve.json.example)
```

`serve.json` proxies `https://<TS_CERT_DOMAIN>/` to `http://127.0.0.1:8787`.

### 3. Container Station

Create a new application/stack from `worker/docker-compose.upload.yml`, with
`TS_AUTHKEY` set to the `tag:gravure-nas` auth key (Container Station → stack
environment / `.env`; never commit it).

- `gravure-upload` binds `127.0.0.1:8787` only, mounts
  `/share/KGAUTOMATION:/share/KGAUTOMATION` and
  `/share/Container/gravure-worker:/app:ro` (so it reads `worker.env`).
- `gravure-tailscale` joins the tailnet as `gravure-upload`, tagged
  `tag:gravure-nas`, and serves the HTTPS endpoint.

Restart the existing `gravure-agent` worker container so worker 1.5 is running.

Checks (on the NAS / via Container Station terminal):
```
docker exec gravure-upload python /app/gravure_upload_server.py --check
```
Expected: authenticated user, output root `/share/KGAUTOMATION`, exists/writable,
bind `127.0.0.1:8787`, max 1000 MB.

Health check from a laptop that is on the tailnet:
```
curl https://gravure-upload.<tailnet>.ts.net/health
```
Expected: `{"ok": true, "service": "gravure-upload", "version": "1.0", "max_upload_mb": 1000}`
(certificate can take a minute on first start).

### 4. User laptops

Install Tailscale on each uploading laptop and join with the
`tag:gravure-uploader` auth key (or invited user + tag):

```
tailscale up --authkey=<tskey-auth-...> --hostname=<user>-laptop
```
(GUI app: Sign in / use auth key from the app menu; Windows CLI is
`C:\Program Files\Tailscale\tailscale.exe`.)

Only uploading laptops need this. People who only view ERP do not.

### Local Network Access permission (Edge/Chrome)

Modern Edge/Chrome (142+) treat requests from a public HTTPS ERP origin to a
Tailscale/LAN IP as Local Network Access. On the first upload the browser asks
for permission - click **Allow**, or the request is blocked before it reaches
the upload server (the page shows "Cannot reach the upload endpoint").

On a station PC managed by an administrator, pre-allow the ERP origin instead
of clicking the prompt. Edge:

```powershell
$key = 'HKLM:\SOFTWARE\Policies\Microsoft\Edge\LocalNetworkAccessAllowedForUrls'
New-Item -Path $key -Force | Out-Null
Set-ItemProperty -Path $key -Name '1' -Value 'https://krunal.kreativgravures.com' -Type String
```

Chrome uses the same value under
`HKLM:\SOFTWARE\Policies\Google\Chrome\LocalNetworkAccessAllowedForUrls`.
Add the production ERP origin when it differs, then restart the browser and
reload the ERP page. Check `edge://policy` / `chrome://policy` if unsure.

### 5. Deploy the ERP Client Script

From this repo machine (with `engine/.env` configured):

```powershell
$env:GRAVURE_UPLOAD_URL = "https://gravure-upload.<tailnet>.ts.net"
python scripts/create_upload_client_script.py --apply
```

Then hard-refresh the ERP page (Ctrl+F5) and test on a job in `Folders Created`:
- drop a small test file as a normal ERP user;
- watch the progress bar / percentage / speed;
- table shows `Received` with SHA-256 and the file is in the right NAS subfolder;
- job moves to `Files Received` on the first file.

## What was removed (old design)

- Panel no longer POSTs to `/api/method/upload_file`, never creates an ERP
  `File` copy, no Pending->worker-download path, no "ERP copy kept" cleanup.
- Worker 1.5 no longer lists `Pending`/`Failed` file rows, downloads ERP copies,
  or deletes `File` documents.
- Kept: folder creation, workflow, read-only NAS discovery ("Refresh Now" for
  files copied via a mapped drive), Files tables, auto-refresh, open-folder link.
- `Gravure File` fields `erp_file` and `attempts` are now unused but left in the
  live layout (harmless) until a separate layout cleanup is approved. Old
  `Pending`/`Failed` rows in ERP are not auto-retried; they stay as history.

## Rollback

Container Station → stop/remove the two new services (`gravure-upload`,
`gravure-tailscale`). Restore the previous Client Script from git history
(`git show HEAD:worker/gravure_upload_panel.js` before this change) and the
previous worker files, then redeploy via the old scripts. No ERP schema change
was made by this feature.
