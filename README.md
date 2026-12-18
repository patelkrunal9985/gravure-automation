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
| `agent/main.py` | Phase 2 agent — writes real job folders + XML (FastAPI, port 8081) |
| `NAS_AGENT_SETUP.md` | NAS/agent deployment notes + the KGAUTOMATION safety rule |
| `scripts/build.mjs` | Builds `dist/` for Cloudflare Pages |
| `scripts/check_js_syntax.cjs` | Syntax-checks the inline module script in `dashboard_v4.html` |
| `scripts/test_agent_guard.py` | Tests that the agent refuses to write outside `KGAUTOMATION` |
| `scripts/redraw_assist.py` | Redraw-assist pack builder: editable OCR draft + unverified close-match font list for customer proof/picture PDFs |
| `REDRAW_ASSIST.md` | Artist workflow for redrawing customer artwork + mandatory human check before customer/engraving |
| `dashboard_mockup_v3.html` | Layout reference only (not shipped) |

---

## NAS write safety — `KGAUTOMATION` only

The NAS volume holds live production folders. The agent therefore enforces, in
code, that the configured output root is itself a folder named `KGAUTOMATION`
(`agent/main.py` → `safe_root()`), and that every path it builds stays inside
that root (`assert_inside()`). Any other root gets HTTP 400 before a single
file is written.

The dashboard does **not** silently fall back to the placeholder writer when the
agent rejects a request; it shows the refusal. The placeholder writer only runs
if the agent is unreachable *and* the operator explicitly confirms it.

See `NAS_AGENT_SETUP.md` for the still-missing NAS details.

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

The deployed site is the same dashboard, with a Pages Function
(`functions/api/[[path]].js`) doing the job `engine/proxy_server.py` does locally.

### Current deployment

| Item | Value |
|---|---|
| Production URL | https://gravure-automation.pages.dev |
| Cloudflare account | `fc07d525bdbf9bec96bcd4e5a35ae1e5` |
| Pages project | `gravure-automation` |
| Build command | `npm run build` |
| Build output directory | `dist` |
| Access gate | **none** — the site is publicly reachable by design |

### Security posture (deliberate, accepted)

Cloudflare Access was configured and then **removed on request**. The site is
public. Everyone reaches it with the normal dashboard login.

That means the only thing between a stranger and this dashboard is the
**client-side** login in `dashboard_v4.html`:

- `localStorage` holds users, hashes, roles and the audit log — there is no server.
- `admin` / `admin` is seeded in the file.
- Any visitor can load the page and sign in as `admin`.
- The `/api/*` proxy forwards whatever ERP credentials the caller supplies, so a
  stranger still needs valid ERP credentials to read ERP data. They just do not
  need permission to load the app.

If a gate is ever wanted again: Zero Trust → Access → Applications →
Add self-hosted app → domain `gravure-automation.pages.dev` and
`*.gravure-automation.pages.dev`, policy Allow with an email list, One-time PIN
identity provider.

### Redeploying

Because the project was created by direct upload, `git push` does **not**
auto-deploy yet. Two options:

**a) Connect the repo (recommended, one-time click):**
Cloudflare dashboard → Workers & Pages → `gravure-automation` → **Settings** →
**Build & deployments** → **Connect to Git** → pick
`patelkrunal9985/gravure-automation`, branch `main`. Every push then redeploys.

**b) Deploy manually:**

```powershell
$env:CLOUDFLARE_API_TOKEN = "<token with Pages:Edit>"
$env:CLOUDFLARE_ACCOUNT_ID = "fc07d525bdbf9bec96bcd4e5a35ae1e5"
npm run build
npx wrangler pages deploy dist --project-name gravure-automation --branch main
```

### ERP credentials in the cloud build

Once past Access, log in and go to **Settings → ERP**, paste the API key and
secret, then **TEST CONNECTION**. They are stored only in that browser's
`localStorage`; nothing is written to Cloudflare.

> If the ERP ever blocks non-allowlisted source IPs, the Pages Function returns
> `502`. In that case keep using the local proxy for ERP access.

---

## Notes / known gaps

- **Nothing is written to disk from the browser.** Folder and XML creation needs
  Phase 2 (`gravure-agent`) running on a machine that can reach the NAS.
- **`fields=` is ignored on single-document ERP reads.** Frappe's
  `/api/resource/Sales Order/<name>` always returns the whole document, including
  `items` (with rates) and `taxes`. The list endpoint does honour `fields`, but it
  does not return `custom_color_details`, and the `Color Details` child doctype
  cannot be read directly (`Insufficient Permission`). So the dashboard fetches
  the full document and deliberately displays only the whitelisted header fields
  plus the colour table. Financial and item data are received but never shown.
- Several Sales Order fields have **no ERP source at all** (screen ruling, proof
  substrate, eye-mark position, copper thickness, trap width, quality mode).
  Those stay `UNKNOWN` — they are not defaulted.
- `custom_ink_type`, `custom_gravure_proof_no`, `custom_proof_match_with`,
  `custom_web_direction` are empty on every Sales Order in ERP.
