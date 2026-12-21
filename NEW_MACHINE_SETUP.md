# New machine setup — agent handoff

The procedure for bringing this repo up on another machine (VM, server, or a
second laptop) with OpenCode. Written to be **executed by an agent**, not read as
background.

If you are the agent being asked to "pull the project and set it up": follow the
steps in order, stop at the first FAIL, and report exactly what the check said.
Do not improvise around a failed step.

---

## The prompt to paste into the new OpenCode

> Read `NEW_MACHINE_SETUP.md` in this repo and do it end to end. Follow the
> stop conditions exactly. Do not apply anything with `--apply`, do not start a
> worker, and do not write to the ERP. When you finish, give me the readiness
> summary and anything that needs my decision.

---

## Ground rules for this setup

These come from `AGENTS.md` and are not negotiable during setup:

1. **Read-only.** Setup performs no ERP writes, no NAS writes, and no
   `--apply` on any script. Every check is a GET or an offline test.
2. **No secrets in git.** `engine/.env`, `worker/worker.env`, `agent/.env`,
   `agent/cloudflared.yml` are gitignored. Never commit them, never paste a key
   into a tracked file, never echo a key to the terminal.
3. **One worker only.** The NAS container `gravure-agent` is the sole poller of
   the ERP job queue. Never start a worker from the new machine against the same
   ERP, not even "just to test". `--check` and `--dry-run` are the only allowed
   modes there.
4. **No guessing.** If a value is not in a verified source it is `UNKNOWN`; a
   missing required value stops the step.
5. **`frappe_app/` is not installed** and must not be installed.
6. **Writes go to `KGAUTOMATION` only** — relevant only if this machine will run
   the worker, which it normally will not.

---

## Step 1 — get the code

Already cloned on this machine? Pull instead of re-cloning:

```bash
cd gravure-automation
git pull --ff-only
```

Fresh machine:

```bash
git clone https://github.com/patelkrunal9985/gravure-automation.git
cd gravure-automation
```

```powershell
git clone https://github.com/patelkrunal9985/gravure-automation.git
cd gravure-automation
```

Verify you are on the expected history:

```bash
git log --oneline -1
```

Expected: `New machine setup: bootstrap check + handoff doc` or anything newer.
If the top commit is older than that, the pull did not happen.

**OpenCode note:** start OpenCode **from the repo root** (`cd gravure-automation`
then `opencode`). OpenCode 2 discovers `AGENTS.md` from the workspace up to the
project root; if the workspace is a parent folder, the project rules are not
loaded and the agent loses the `KGAUTOMATION` and no-guessing rules.

---

## Step 2 — tooling

| Tool | Minimum | Check |
|---|---|---|
| Python | 3.10 | `python --version` / `py --version` |
| Git | any | `git --version` |
| Node | 18 (optional) | `node --version` — only for `node --check` and `npm run build` |

The ERP scripts use **only the Python standard library**. No `pip install` is
needed for anything in `scripts/` except the two legacy checks in step 6.

---

## Step 3 — recreate the secrets (not in git)

Only `engine/.env` is required. It holds the three values every `scripts/*.py`
needs.

```bash
cp engine/.env.example engine/.env
```

```powershell
Copy-Item engine\.env.example engine\.env
```

Fill in:

```
FRAPPE_SITE=https://krunal.kreativgravures.com
FRAPPE_API_KEY=<key>
FRAPPE_API_SECRET=<secret>
```

The key/secret come from **ERPNext → User → `graphics.api@kreativgravures.com` →
API Access** (or the values already in use on the existing machine). If this
machine is not authorised to hold production API keys, stop here and say so —
the read-only docs still work, but no script that talks to ERP will run.

Create these **only if this machine will do that job**:

| File | Needed when |
|---|---|
| `worker/worker.env` | this machine runs the NAS worker — normally **never** |
| `agent/.env` | this machine runs the legacy FastAPI agent / tunnel |

---

## Step 4 — readiness check

```bash
python scripts/bootstrap_check.py
```

Read-only. It checks the clone, the Python version, `engine/.env`, live ERP
login, `Gravure Settings` readability, both offline test suites, and JS syntax.
Expected shape:

```
[OK] repo root - ...
[OK] git commit - <hash> <subject>
[OK] python - 3.x.y (...)
[OK] engine/.env - site https://krunal.kreativgravures.com, key/secret set (values not printed)
[OK] ERP login - https://krunal.kreativgravures.com as graphics.api@kreativgravures.com
[OK] Gravure Settings readable - worker '1.4', last seen '...', nas_root '/share/KGAUTOMATION'
[OK] offline tests: NAS discovery - ALL PASSED
[OK] offline tests: worker 1.4 overwrite - ALL PASSED
[OK] JS syntax: worker/gravure_files_tables.js
[OK] JS syntax: worker/gravure_upload_panel.js
[SKIP] scripts/check_worker_parity.py - needs fastapi (...)
[SKIP] worker/worker.env - absent - correct unless this machine runs the NAS worker
READY - repo, credentials and offline tests are in order.
```

Exit code 0 and no `FAIL` line = the import is done. `SKIP` is acceptable;
`WARN` is information, not a failure.

**Stop condition:** any `FAIL` line. Fix that one thing and re-run. Do not
continue to step 5 with a FAIL outstanding.

---

## Step 5 — confirm the clone matches live ERP (read-only)

The repo carries the scripts that created the live ERP objects. Run them **without**
`--apply`; they must agree with the server.

```bash
python scripts/apply_jpg_artpro_roles.py
python scripts/apply_files_tables_layout.py
python scripts/deploy_files_tables_script.py
python scripts/create_upload_client_script.py
```

Expected: `Already up to date - nothing to change` / `Client Script already up to
date` on each.

**Stop condition:** if any script says it *would* change something, do not run
`--apply`. That means the new machine's clone is ahead of or behind the live
site. Report the diff to the owner and let them decide which side is correct —
live ERP is the source of truth for data, the repo is the source of truth for
code.

Optional deeper read-only checks:

```bash
python scripts/check_fields_order.py
python scripts/show_nas_smb.py
```

---

## Step 6 — optional extras

Only for the legacy FastAPI agent and two old checks:

```bash
pip install -r agent/requirements.txt
```

Without it, `scripts/check_worker_parity.py` and `scripts/test_folder_rule.py`
cannot import `agent/main.py`. Everything else, including the worker and the
current test suites, runs on stdlib.

Windows clients that need the **Open folder** button (`gravure:` links) run
`worker/gravure-open-folder-installer.bat` once (current user, no admin rights,
no Python). Linux/macOS skip it - the protocol handler is Windows-only.

---

## Step 7 — what the agent must NOT do on the new machine

- ❌ Start a second worker against the live ERP (`gravure_worker.py` without
  `--check` / `--dry-run`).
- ❌ Run any `scripts/*.py` with `--apply` during setup.
- ❌ Install `frappe_app/` as a Frappe app.
- ❌ Commit `.env` files, API keys, or `orders/` output.
- ❌ Point `NAS_ROOT` / `OUTPUT_ROOT` at a volume root or a production folder;
  the leaf must be `KGAUTOMATION`.
- ❌ Copy another machine's global OpenCode config as if it were part of the
  project. The repo tracks no `opencode.json` and no `.opencode/` — model,
  provider auth, skills, MCP servers and keybinds are per-machine state.
- ❌ "Tidy" or delete anything on the NAS.

---

## Step 8 — troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `engine/.env` FAIL | file missing or a value empty | step 3 |
| `ERP login` FAIL `HTTP 401` | wrong/revoked API key | regenerate keys for `graphics.api@kreativgravures.com` |
| `ERP login` FAIL `HTTP 403` | key valid, user lacks the role | `scripts/fix_permissions.py` grants read/report to the API user (dry run first) |
| `ERP login` FAIL `HTTP 530` / `1033` / `tunnel` | Cloudflare tunnel to the site is down | not a code problem; wait or check the tunnel host |
| `ModuleNotFoundError: fastapi` | only affects two legacy checks | step 6, or accept the SKIP |
| `UniqueFieldnameError` from an apply script | duplicate field in a payload | a bug in that script, not in the clone — report it |
| Worker `--check` says `writable: False` | the leaf folder is not named `KGAUTOMATION` or the mount is read-only | fix the mount; never relax `ALLOWED_ROOT_NAME` |
| `gravure:` link does nothing | folder opener not installed | run `worker/gravure-open-folder-installer.bat` on that Windows laptop (current user, no admin) |

---

## Step 9 — report back in this shape

```
Clone        : <path> @ <hash> <subject>
Python       : <version>
ERP          : <site> as <user>  (or FAIL + reason)
Offline tests: <n> OK / <n> FAIL
Live parity  : nothing to change | <list of scripts that would change something>
Skipped      : <what and why>
Needs owner  : <decisions, missing credentials, anything UNKNOWN>
```

Anything that could not be verified belongs under "Needs owner" as **not
verified** — never as an assumption.
