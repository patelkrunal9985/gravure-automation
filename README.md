# Gravure Automation

Pre-press automation for Kreativ Gravures: Sales Order intake → job folders → XML for AE.

**Phase 1 (this repo) is the dashboard only** — login, roles, settings, Sales Order intake, audit log.
No Artpro/Photoshop/Navigator automation yet (that is Phase 2).

---

## Quick start (local)

The dashboard is a static HTML file, but it calls the ERP, and the browser blocks
cross-origin ERP calls. So it must be served through the local proxy.

```powershell
cd engine
python proxy_server.py
```

Then open:

```
http://localhost:8080/dashboard_v4.html
```

- Opening the file directly via `file://` will **not** work (fetch + localStorage are blocked).
- Seeded login: `admin` / `admin`.

### ERP credentials

Copy `engine/.env.example` to `engine/.env` and fill in your Frappe API key/secret,
or enter them in the dashboard under **Settings → ERP** (they are stored per browser
in `localStorage` and sent to the ERP as `Authorization: token <key>:<secret>`).

`engine/.env` is git-ignored. Never commit it.

---

## Project layout

| Path | Purpose |
|---|---|
| `dashboard_v4.html` | **The Phase 1 product** — single-file dashboard |
| `engine/proxy_server.py` | Local HTTP server + ERP proxy (solves CORS locally) |
| `engine/build_from_erp.py` | Sales Order → `fields` → `build_job()` → `write_outputs()` |
| `engine/verify_sales_order.py` | Required-field / consistency checks |
| `engine/erp_client.py` | Frappe REST client |
| `engine/parse_jobcard.py` | `build_job()`, XML writers, provenance |
| `engine/rules.json` | Machine, shop policy, RIP routing, colour maps |
| `engine/ERP_SALES_ORDER_MAPPING.md` | Field map + provenance model |
| `functions/api/[[path]].js` | Cloudflare Pages Function — same proxy, in production |
| `scripts/build.mjs` | Builds `dist/` for Cloudflare Pages |
| `dashboard_mockup_v3.html` | Layout reference only (not shipped) |

---

## Data integrity rules

These are not optional:

1. **Never invent a value.** No silent fallbacks, no "sensible defaults", no placeholders.
   If a value is not present in a verified source it is `UNKNOWN`.
2. **Never state an unverified fact.** Query the ERP before asserting anything about it.
3. **Provenance travels with the value** — `SOURCE` (ERP field), `DERIVED` (rule id), `UNKNOWN`.
4. **Unknown blocks.** A missing required value stops the job at intake.
5. **Local files are not ground truth.** `orders/` may contain jobs that do not exist in ERP.

---

## Deploying to Cloudflare Pages

The deployed site is the same dashboard, with a Pages Function doing the job
`engine/proxy_server.py` does locally.

### Prerequisites

- A Cloudflare account with the domain/zone you want to use.
- This GitHub repository (already pushed).

### 1. Create the Pages project

Cloudflare dashboard → **Workers & Pages** → **Create** → **Pages** → **Connect to Git**.

| Setting | Value |
|---|---|
| Repository | `patelkrunal9985/gravure-automation` |
| Production branch | `main` |
| Framework preset | *None* |
| Build command | `npm run build` |
| Build output directory | `dist` |

Every push to `main` then redeploys automatically.

### 2. Lock it down with Cloudflare Access

**This is required.** The dashboard is an internal business tool and the proxy
will forward whatever ERP credentials the caller supplies.

Cloudflare dashboard → **Zero Trust** → **Access** → **Applications** → **Add an application**
→ **Self-hosted**.

- Application domain: your Pages domain (e.g. `gravure.pages.dev` and/or a custom domain).
- Policy: **Allow**, action `Allow`, include rule `Emails` → your team's email addresses.
- Session duration: 8–24 hours.
- Add an **Identity provider** (One-time PIN by email is free and works instantly).

Without this step the site is public.

### 3. Enter ERP credentials in the dashboard

Once logged in, go to **Settings → ERP** and paste the API key / secret, then
**TEST CONNECTION**. Those credentials live in that browser's `localStorage` only —
they are never stored in Cloudflare.

> If the ERP blocks non-allowlisted IPs, the Pages Function will return `502`.
> Allow Cloudflare's egress, or keep using the local proxy for ERP access.

### Manual deploy alternative

```powershell
npm run build
npx wrangler pages deploy dist --project-name gravure-automation
```

---

## Notes / known gaps

- **Nothing is written to disk from the browser.** Folder and XML creation needs
  Phase 2 (`gravure-agent`) running on a machine that can reach the NAS.
- Several Sales Order fields have **no ERP source at all** (screen ruling, proof
  substrate, eye-mark position, copper thickness, trap width, quality mode).
  Those stay `UNKNOWN` — they are not defaulted.
- `custom_ink_type`, `custom_gravure_proof_no`, `custom_proof_match_with`,
  `custom_web_direction` are empty on every Sales Order in ERP.
