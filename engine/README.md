# Gravure Job-Card → XML Engine

Turns an ERP **job card PDF** into **N-color** XML job tickets for Esko Automation Engine.
Supports **1 to 10 colors** (and any mix of process / spot / white / varnish).

## Why this exists
Every order varies: 1 color or 9 colors, some with white backing, some with spots or varnish.
This engine reads **however many color rows are filled** on the card and generates that many
cylinders — no hardcoding.

## What it generates (per job)
```
orders/<JobNo>/
├── <JobNo>_master.xml          # one job, all cylinders + automation flags
├── <JobNo>_CYL1_K.xml          # one ticket per cylinder (for RIP hot folders)
├── <JobNo>_CYL2_C.xml
├── ...
└── <JobNo>_summary.md          # operator-readable summary + warnings
```

## Usage
```powershell
# From a PDF job card
python engine\parse_jobcard.py "C:\path\to\KG2627070276.pdf"

# From pre-extracted text (offline testing / batch)
python engine\parse_jobcard.py --text "engine\samples\DEMO_9COLOR.txt" --jobno KG2627099001
```

## What it reads from the card
- Order No, Job Name, Customer / Ship-To, dates
- Color Specification table (rows 1–10, two-column aware) → **cylinder count = filled colors**
- Cylinder geometry: Final Dia, MS Dia, circumference, length, engrave width, add width, bore, keyway
- Layout: Design Height × Repeats, Design Width × Lanes
- Print side (REVERSE/SURFACE), Proof substrate

## Rules applied automatically (`rules.json`)
| Rule | Logic |
|------|-------|
| **Color type** | process / spot / White_Backing / Technical (varnish, die-line…) |
| **White choke** | ON only if white ink present **and** substrate is not already white |
| **Mirror flip** | ON if Print Side = REVERSE |
| **RIP routing** | ruling LPI → RIP_500 / RIP_1000 / RIP_2000 |
| **Cylinder count** | one per filled color row (1:1) |

Edit `rules.json` to match your plant (ruling bands, ink names, white keywords, etc.).

## Filename abbreviations
| Color | Abbrev |
|-------|--------|
| Black / Cyan / Magenta / Yellow | K / C / M / Y |
| PANTONE 485 C | P485 |
| WHITE 1 / WHITE 2 | W1 / W2 |
| VARNISH | VARN |

## Air-gap / safety
- Writes only under `orders/<JobNo>/` and only deletes **its own** `<JobNo>_*.xml` before regenerating.
- Never touches source PDFs or other jobs.
- If a value is missing or guessed, it appears under **Warnings** in the summary.

## Edge cases handled
- 2-column color tables (`1 BLACK 6 PANTONE 300 C`)
- Single-column tables (`1 BLACK`)
- Rows 5 and 10 left blank
- Spot names containing digits (`PANTONE 485 C`) without mis-reading the trailing column index
- No screen ruling on card → default from `rules.json` (warned)

## Roadmap (next connectors)
1. PowerShell/`.bat` watcher that calls this engine on every new PDF in `00_JobCards_Intake\`.
2. AE "Folder Access" trigger already runs on XML → point it at `orders\<JobNo>\<JobNo>_master.xml`.
3. ArtPro+ action: split to single-color plates per `<Cylinder color=...>`, mirror if `<MirrorRequired>true`.
4. Submit each `<JobNo>_CYL*_*.xml` to the RIP folder in `<RIPFolder>`.
