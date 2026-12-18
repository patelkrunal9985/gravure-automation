# Redraw assist — editable OCR draft + font-candidate list

> **Human check is mandatory.** Every redrawn PDF is checked by a human artist
> before it goes to a customer proof or to engraving. The tool never claims a
> font match is exact; it gives the artist a short list to try and confirm.

Customers usually send a JPG, a picture PDF or an outlined proof PDF, and
normally cannot send the fonts (commercial font licences or custom lettering).
The shop therefore redraws the artwork. `scripts/redraw_assist.py` takes over
the mechanical part of that redraw:

- measure what is actually in the customer file (no live fonts, outlined
  vectors, raster picture, spot-colour names, page size);
- keep a clean reference of the artwork clipped to each label side, without
  proof-sheet dimension lines / colour cards around it;
- OCR every line of text and put it into a PDF as **real editable text** on
  its own layer, so the artist can correct the wording and apply a real font;
- rank the fonts installed on the machine by visual shape similarity for each
  OCR line, with a side-by-side specimen sheet;
- save a crop of every text line so weak lines can be sent to an online font
  finder, or traced as outlines.

It does **not** claim to produce final artwork, and it does not silently pick a
font. Font candidates and OCR text are guides for the artist.

## Where it sits in the workflow

```
Customer file arrives (JPG / picture PDF / outlined vector PDF / AI)
        |
        v
1. TRIAGE      `redraw_assist.py inspect <file>` (and Forge prepress report
               `content_profile` + warning when live text runs = 0)
               live text/fonts?  raster picture?  outlined vectors?  spot names?
        |
        v
2. CLIP        Operator marks the artwork rectangle(s) per label side
               (exclude rulers, registration marks, dimension text, colour cards,
                proof legend, proof info panels)
        |
        v
3. DRAFT PACK  `redraw_assist.py pack ...`
               artwork_reference.pdf
               editable_draft.pdf           (artwork + editable OCR layer)
               ocr_text_only_draft.pdf      (editable OCR text on white)
               font_candidates.html/.json   (unverified close-match list)
               line_crops/                  (for online finders / tracing)
        |
        v
4. ARTIST      Redraw / correct OCR text / try candidate fonts at print size /
               use online font finder or trace logo lettering; never silently
               substitute a similar font
        |
        v
5. HUMAN CHECK (mandatory) — compare redrawn PDF against customer reference:
               wording, font match, barcode digits & symbology, spot/process
               colours, dimensions, bleed, layout, small print. Record the
               confirmed fonts for this customer/design so repeat jobs reuse a
               template.
        |
        v
6. ONLY THEN   customer proof / approval, and normal Forge prepress + engraving
```

The font candidate list is intentionally shown as **candidates only**. The
artist can confirm a match, choose an approved substitute with customer
approval, or trace the lettering as outlines. The confirmed font is recorded
per customer/design template; future repeats skip the search.

## Commands

Install the dependencies once in the Python used for the tool:

```powershell
py -m pip install pymupdf pillow numpy opencv-python rapidocr-onnxruntime fonttools reportlab
```

Inspect a customer file (read-only):

```powershell
py scripts/redraw_assist.py inspect "customer_file.pdf" --json inspect.json
```

Build a pack for one PDF. `--clip` is `page:x0,y0,x1,y1[:label]` in PDF points
using PyMuPDF page coordinates (origin top-left, 1-based page number). Repeat
`--clip` for each label side. Clip coordinates are measured from the file, not
guessed; `inspect` and a PDF viewer/illustrator show the page geometry.

```powershell
py scripts/redraw_assist.py pack "customer_file.pdf" ^
  --out "packs\SO_NUMBER_redraw" ^
  --clip "1:61.45,61.31,684.8,231.31:Label side" ^
  --dpi 300
```

For a two-sided label:

```powershell
py scripts/redraw_assist.py pack "proof.pdf" ^
  --out "packs\SO_NUMBER_redraw" ^
  --clip "1:303.2,238.3,1239.0,906.5:Side 1 (left panel)" ^
  --clip "1:1239.0,238.3,2174.4,906.5:Side 2 (right panel)"
```

Performance controls for font matching:

- Font matching is batched **font-major** — each installed font is opened once
  per pass and compared with every OCR line in the region, instead of being
  reopened for every line. Per-line masks are not cached across lines.
- Face chunks are compared in parallel worker processes. `--font-workers N`
  sets the number of processes (`0` = auto, up to 8 CPU cores; `1` = single
  process, useful for debugging). If worker spawn fails, the tool falls back
  to the single-process batch and says so on the console.
- `--no-font-match` skips local font matching entirely when only OCR text is
  needed.
- OCR itself remains CPU-only and is the slow part on text-dense back panels
  (it scales with the number of detected text lines, not the matched fonts).
- Verified on the 20-line FR sample: the candidate lists and scores were
  identical before and after the change (20/20 same top family, 0.000 score
  difference), while font matching dropped from 34.9 s to 3.3 s.

## What is inside a pack

| File | What it is |
|---|---|
| `editable_draft.pdf` | Clipped artwork plus OCR lines as real editable text on layers (`ARTWORK_REFERENCE` and `OCR_TEXT_EDITABLE_VERIFY`). The OCR guide is magenta so it is visibly a draft overlay; hide/show layers in Acrobat/Illustrator. |
| `ocr_text_only_draft.pdf` | The same editable OCR text on white pages, coloured approximately like the source. Use this to edit text and apply the chosen font. |
| `artwork_reference.pdf` | Clean clipped artwork only — original vectors/rasters preserved, no OCR layer, no proof furniture outside the supplied clip. |
| `font_candidates.html` | Open in a browser: original line crop, OCR text, and the closest installed fonts with specimen images and similarity scores. Searchable. |
| `font_candidates.json` | The same candidate list in JSON. |
| `ocr_lines.json` | OCR lines, box positions, source colours, crop filenames. |
| `line_crops/` | Colour crops of every OCR line at the render DPI — ready to upload to a font-identification service. |
| `report.json` | Full measured report: source hashes, PDF metadata, page boxes, fonts/text/images/vectors, separations, clips, OCR and candidate metadata. |
| `README.md` | Plain-English pack notes and the artist checklist. |

## How candidates are ranked (and why a top result is not proof)

Each OCR line is turned into a binary ink mask and compared with the same text
rendered in every locally installed font that covers its characters. The score
combines shape overlap (Dice) with width/aspect agreement. The top distinct
font families are shown with a specimen. Font matching runs font-major (each
font opened once per pass) in parallel worker processes; `--font-workers 1`
forces a single process. OCR is separate and stays CPU-bound.

Limits the artist must know:

- A candidate score is a **shape similarity hint**, not a font identification.
  Similar serif/sans/display fonts can score close; one wrong weight or tracking
  still makes a wrong label.
- OCR text can miss spaces or misread characters; matching uses the OCR string,
  so a bad OCR read can lower the real font's score.
- Small body copy, text over photos, outlined/condensed styling, script logos
  and accented/multilingual text are less reliable.
- Only fonts installed on the machine are searched. Custom/brand fonts are not
  in any catalogue; a finder may still suggest a near-twin. Use `line_crops/`
  with an online finder, or trace lettering as outlines.
- The editable PDF uses a neutral embedded guide font (Vera) only so the OCR
  text is editable. It is **not** a suggested typeface.

## Sample clips from the 2026-12-17 pilot

These are the measured artwork rectangles used for the five pilot files
(points, PyMuPDF top-left origin). Keep them as examples only — each new file
still has to be clipped from its own measured geometry.

| Pilot | Page | Clip rectangles (x0,y0,x1,y1) | What is excluded |
|---|---|---|---|
| Anelli 300g JM Marine (`Anelli E Ciuffi Di Calamaro 300g.pdf`) | 1 | left `36.714,36.714,649.194,819.354` · right `721.674,36.714,1334.154,819.354` | BlueReflex proof card below the labels |
| DEK26 Italiamo Whole Squid proof | 1 | left `303.2,238.3,1239.0,906.5` · right `1239.0,238.3,2174.4,906.5` | Lidl artwork legend / supplier panels above and around |
| Sepia Faraonica preview | 1 | left `48.86,91.08,743.7,641.0` · right `743.7,91.08,1438.54,641.0` | dimension lines above/around and ICON proof card below (page 2 holds technical separations) |
| Anelli 10x800g Print FR | 1 | `61.45,61.31,684.8,231.31` | BlueReflex proof card below and dimension lines |
| Anelli 10x800g Print RT | 1 | `61.45,61.31,684.8,231.31` | BlueReflex proof card below and dimension lines |

## Artist sign-off checklist (before customer / engraving)

- [ ] Every text line checked against the original — wording, spelling, spaces,
      punctuation, accents, numbers, e-mail/addresses and legal copy.
- [ ] Every font confirmed by side-by-side comparison at print size (or approved
      substitute recorded, or lettering traced as outlines).
- [ ] Barcode digits and symbology decoded and checked (quiet zone included).
- [ ] Colours / spot names checked against the customer reference and order
      spec; no accidental conversion of spot to process.
- [ ] Dimensions, scale, bleed and cut/crease/die lines checked.
- [ ] Small print still legible after production scaling.
- [ ] Redrawn PDF compared side-by-side / overlay with the customer's original.
- [ ] Confirmed fonts and the approved master saved to the customer/design
      template for repeats.
- [ ] Normal Forge prepress checks run and a human has checked the final PDF
      before customer proof / approval / engraving.

## Integrity rules

- The customer PDF is only read; the tool writes only inside `--out`.
- Proof furniture is not auto-removed: use measured clip rectangles. A clip
  that covers the whole page is flagged in the pack README.
- Values in the report are measured from the file; where something is unknown
  it is reported as unknown rather than guessed.
- Do not upload confidential customer artwork to an online service without the
  shop's permission; `line_crops/` makes the choice explicit per line.
- This tool is an assistant for the redraw stage. It does not change Forge
  production behaviour, the NAS write rule (`KGAUTOMATION` only), or the
  requirement for human checking. Forge's own report only adds measured
  `content_profile` fields and a warning when live text runs = 0; it never
  auto-rewrites artwork or substitutes fonts.
