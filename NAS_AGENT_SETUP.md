# NAS + Agent setup (QNAP)

Status: **blocked — waiting on NAS details.** Nothing in this file is verified
against the actual NAS yet. Unknown values are marked `TODO`, not guessed.

## What the agent is

`agent/main.py` is a FastAPI service that writes the real job folders and XML
files. It has filesystem access; the browser does not. The dashboard calls it
over HTTP at the URL in **Settings → ERP → Gravure Agent**.

```
Browser (dashboard, anywhere)
   │  HTTPS  POST /api/jobs/check, /api/jobs/create
   ▼
Agent (Python, on a machine that can see the KGAUTOMATION share)
   │  local filesystem writes
   ▼
<KGAUTOMATION>/<YYYY>/<Month>/<Customer>/<SO>/
      Artpro Approved/  Kreativ Files/  Customer Files/  XML/
```

## Hard safety rule (enforced in code)

The NAS also holds **live production folders**. The agent therefore refuses to
write unless the configured root is itself a folder named `KGAUTOMATION`
(`ALLOWED_ROOT_NAME` in `agent/.env`, checked in `safe_root()`), and it refuses
any path that resolves outside that root (`assert_inside()`).

Consequences:

- `NAS_ROOT=\\NAS` → refused
- `NAS_ROOT=\\NAS\KGAUTOMATION` → accepted
- `NAS_ROOT=\\NAS\KGAUTOMATION\Jobs` → refused (leaf must be `KGAUTOMATION`)
- `NAS_ROOT=/share/CACHEDEV1_DATA/KGAUTOMATION` on a QNAP → accepted

The agent never deletes folders. Overwrite only rewrites the files it generates
inside the `SO` folder, and only after the operator confirms in the dashboard.

## What is still needed (TODO)

| Item | Value | Notes |
|---|---|---|
| QNAP SMB share name | `TODO` | You created the folder `KGAUTOMATION`; confirm it is exported as an SMB share with that exact name |
| SMB user with R/W on `KGAUTOMATION` only | `TODO` | Do not use `admin` |
| SMB password | `TODO` | Stored only on the agent host |
| Reachable address for the agent host | `TODO` | Tailscale IP (`100.x.y.z`) preferred; LAN IP only if the agent host is on-site |
| Where the agent will run | `TODO` | NAS itself (Container Station), or an always-on VM that mounts the share |
| QNAP model / QTS version | `TODO` | Determines Container Station vs. native Python |

## Path A — agent on the QNAP (Container Station)

Untested here; requires Container Station on the QNAP.

1. Container Station → create an application from a compose file.
2. Mount the share **inside** the container at a path whose leaf is
   `KGAUTOMATION`, e.g. `/share/KGAUTOMATION`.
3. Set `LOCAL_ROOT=/share/KGAUTOMATION`, `STORAGE_MODE=local`.
4. Expose port 8081 on the LAN only.
5. Add a Cloudflare Tunnel container if remote users must reach it.

## Path B — agent on an always-on Linux box, share mounted over SMB

```
# on the agent host
sudo apt install -y cifs-utils
sudo mkdir -p /mnt/KGAUTOMATION
# credentials file, root-only
sudo install -m 600 /dev/null /etc/kgautomation-cred
# then edit /etc/kgautomation-cred:
#   username=<TODO>
#   password=<TODO>
sudo mount -t cifs //<TODO-nas-address>/KGAUTOMATION /mnt/KGAUTOMATION \
  -o credentials=/etc/kgautomation-cred,uid=$(id -u),gid=$(id -g),vers=3.0,iocharset=utf8
```

Verify the mount is the automation share and nothing else before starting the
agent: `ls /mnt/KGAUTOMATION` must show only automation content.

`.env` for that host:

```
STORAGE_MODE=local
LOCAL_ROOT=/mnt/KGAUTOMATION
ALLOWED_ROOT_NAME=KGAUTOMATION
AGENT_PORT=8081
```

## Reaching the agent over HTTPS (required in practice)

The dashboard is served over `https://`, and a browser refuses to let an
`https://` page call an `http://` agent (mixed content). An agent behind a
router is not reachable from the internet anyway. A Cloudflare tunnel solves
both: `cloudflared` dials **out** to Cloudflare, and the agent gets a normal
`https://` hostname. No port forwarding, no VPN, no inbound firewall rule.

One tunnel per service. `KT-PC → kt.kreativgravures.com` already serves the
dashboard; the agent gets its own `gravure-agent → agent.kreativgravures.com`.
They are separate so an ingress change to one cannot break the other.

Setup, once per machine:

```powershell
cloudflared tunnel login
cloudflared tunnel create gravure-agent
# copy agent/cloudflared.yml.example -> agent/cloudflared.yml and fill in the
# tunnel UUID + the absolute path to the <uuid>.json that `create` printed
cloudflared tunnel --config agent/cloudflared.yml route dns gravure-agent agent.kreativgravures.com
```

Every day:

```powershell
.\scripts\start_agent_tunnel.ps1            # agent + tunnel, prints the settings
.\scripts\start_agent_tunnel.ps1 -NoTunnel  # agent only (same machine)
```

The script starts the agent, starts the tunnel, then **verifies** the result by
calling `https://agent.kreativgravures.com/health` through the tunnel — it does
not just report that a process started.

> Always pass `--config`. Without it `cloudflared` silently falls back to
> `%USERPROFILE%\.cloudflared\config.yml`, and that file's ingress rules are
> used instead. The symptom is a bare `404` for a tunnel that is clearly
> running. This actually happened here while setting it up.

## Access control (required once the agent is public)

A tunnelled agent is reachable by anyone who knows the hostname, and it can
create folders. So `agent/main.py` requires a shared key on every `/api/*` call:

```
# agent/.env
AGENT_API_KEY=<long random string>
AGENT_HOST=127.0.0.1        # loopback; cloudflared connects locally
AGENT_PORT=8081
```

- missing or wrong `X-Agent-Key` → `401`, nothing is created
- `/health` stays open (it exposes nothing)
- `/api/config` reports `auth_required`, so the dashboard can warn when the
  agent is running with no key at all
- the dashboard sends the key from Settings → ERP → **Agent API key**

## Folder paths (the OPEN buttons)

The agent reports paths on **its own** machine (`/share/KGAUTOMATION/...` on the
NAS, `C:\...` on Windows). Settings → ERP → **Folder paths** maps that onto the
path the operator can actually use:

| Field | Example |
|---|---|
| Agent sees it as | `/share/KGAUTOMATION` |
| You open it as | `\\100.114.232.106\KGAUTOMATION` |

With that filled in, `GET`ting the folder shows `\\100.114.232.106\KGAUTOMATION\2627\July\...`
and the agent's own path is shown underneath for reference. Matching is
case-insensitive and separator-insensitive, and a path outside the prefix is
left alone (never approximated).

No browser may launch Explorer from a web page — `file://` navigation is
blocked from `http(s)`. So the OPEN buttons **copy** the mapped path; paste it
into Explorer (`Win+E`, then `Ctrl+L`). With the mapping configured, what gets
copied is the path that works on the operator's machine, not the container's.

## Who decides the path

The **agent** does. `OUTPUT_ROOT` in `agent/.env` is the only thing that decides
where files land; the dashboard cannot override it (any path it sends is logged
and ignored). The dashboard shows the effective root when you press
**TEST AGENT**, which reads `GET /api/config`.

| Setting | Where |
|---|---|
| Where files are written | `agent/.env` → `OUTPUT_ROOT` (must end in `KGAUTOMATION`) |
| Agent reachable at | Dashboard → Settings → ERP → Agent URL |
| Storage mode / root fields in the dashboard | Informational only; they do not choose the write path |

Folder layout written per job — derived from the Sales Order number, never from today's date:

```
KG2627070283
  KG   prefix (2 letters)
  2627 year folder   (the 4 characters after the prefix, verbatim)
  07   month digits -> "July"
  0283 serial

<KGAUTOMATION>/2627/July/<Customer>/KG2627070283/
    XML/                  <- <SO>_master.xml, <SO>_CYL*.xml
    <SO>_summary.md
    <SO>_erp_source.json  <- exact ERP payload the job was built from
    Artpro Approved/   Kreativ Files/   Customer Files/   (empty)
```

`POST /api/folders/ensure {so, customer}` creates just the tree (no XML, no ERP
access) and is idempotent: an existing job folder is reused, a missing subfolder
is added, nothing is ever deleted or renamed.

Because the path is a pure function of the SO number and customer, re-running a
job can never land in a different month or year.

If any required element has no approved source the agent writes **nothing** and
returns the list of missing elements. The dashboard shows that list.
