# PitStop Pro 26.11 GUI Preflight Runbook (Forge output)

Screenshot-verified procedure for running **read-only** PitStop Pro preflight
checks on a Forge single-page all-separations output PDF, first executed on
`FP-2026-0003039` (2026-12-23) on the shop Acrobat Pro 26 PC.

Companion script: `scripts/pitstop_separation_verify.ps1` (Acrobat COM open
test + pypdf Separation/DeviceN analysis). Run it first; it takes about 15 s
and writes reports to `C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports`.

## Safety rules (non-negotiable)

- Run **only** action lists whose name starts with `Check ...`. They are
  read-only preflights.
- **Never** run `Ensure ...`, `Remap ...`, `Convert ...`, `Make ...`,
  `Generate ...`, `Rasterize ...`, `Set ...`, `Combine ...`, or any other
  editing action list on the live output. PitStop has no scripted guard here
  and these actions modify the open document.
- Double-clicking an action list in the list opens the **Enfocus Action List
  Editor** (no Run button, only OK/Cancel). Back out with Cancel. To run,
  single-click the list to select it in the Action Lists panel and click the
  green **Run** button.
- If a modal says `Application PieceInfo - This document contains PieceInfo
  from TransferFunctions. Press OK to continue editing or Cancel to abort.`,
  click **Cancel** immediately. That dialog means the selected list would edit
  the file.
- Never press Save / Ctrl+S on the live PDF. Close Acrobat without saving.
  After the session verify the SHA-256 of the live output is unchanged.
- Never write reports into the NAS job folder (`...\Kreativ Files`). Reports
  belong in the Forge reports folder or local temp.
- Settings toggles (e.g. "Show results" or report preference) are local UI
  state only; the checks must not change the PDF.

## Environment facts

- Acrobat Pro 26, PitStop Pro 26.11 installed as an Acrobat plugin.
- Action lists (.eal): `C:\Program Files\Adobe\Acrobat DC\Acrobat\plug_ins\Enfocus\PitStop Pro Resources\Action Lists\`
  (categories: `Color`, `Prepress`, `Pantone`, `Bleed`, `Fonts`, ...).
- No PitStop COM/CLI is registered on this machine; `AcroExch.App` COM works
  for open/page validation only. PitStop checks are run through the GUI.
- PitStop panels (Enfocus Navigator, Action Lists, dialogs) are Qt child
  windows of the Acrobat process (`Acrobat.exe`), so they appear in the
  window list under the Acrobat PID.
- On the 1920x1200 display at 125% scaling, screenshots and mouse helpers
  must be DPI-aware (full physical 1920x1200), otherwise the right/bottom of
  the Action Lists panel (including Run) is missed.

## Step-by-step

1. **Open the output read-only.** Launch Acrobat and open the NAS output
   (e.g. `X:\...\FROOTOLA CHOCO GOAL\Kreativ Files\FROOTOLA CHOCO GOAL _processed.pdf`).
   Alternatively run `pitstop_separation_verify.ps1` first, which opens it via
   Acrobat COM and closes without saving.
2. **Open the Action Lists panel.** Acrobat hamburger Menu (top-left) >
   Plugins > PitStop Pro > Action Lists. The panel docks at the left edge.
3. **Set result display.** At the bottom of the panel set **Show results** to
   **Always** (dropdown options: Never / On error / Always). This makes the
   Enfocus Navigator show the result line after each run even when there are
   no errors.
4. **Select a check.** Type a search term in the panel search box (e.g.
   `Ink Coverage`, `Rich Black`, `Pantone Spot`, `complex`, `Page Bleed`,
   `live type`). List entries show as a tree; some names are truncated in the
   narrow panel, so confirm the full name via UI Automation (`TreeItem`
   `Name`), then single-click the item. It must become highlighted.
5. **Run.** Click the green **Run** button at the bottom of the panel
   (physical ~(409, 962) when maximized with the panel docked on the test PC;
   always re-check from a fresh screenshot).
6. **Read the result.** The Enfocus Navigator (floating, top-right) shows
   `Processed with '<list name>'` plus `No errors or warnings` or a
   warnings/errors tree. Record the exact text. For warnings click the
   tree item; the Navigator expands details and object counts.
7. **Optional report.** In the Enfocus Navigator click **Actions** >
   **Show Report**. In the **Create Report** dialog leave style **Regular**
   and click **Show Report**. Acrobat opens a new tab titled
   `<input name> Report.pdf` (in-memory). Use Ctrl+Shift+S (Save As), choose
   "Choose a different folder" if needed, and save with the full target path
   under the Forge reports folder, e.g.
   `C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports\FP-2026-0003039.pitstop-pantone-check.pdf`.
   If a cloud prompt ("star files" / save to cloud) appears, cancel it and
   use local Save As. Saving the report does not save the artwork PDF.
8. **Close.** Switch back to the artwork tab; close Acrobat with Alt+F4 and
   choose **Close all tabs** if prompted. Decline any save prompt for the
   artwork. Dismiss any "Software Update" error dialog with OK; it is
   unrelated to the document.
9. **Verify integrity.** Recompute SHA-256 of the live output and compare to
   the value recorded before the checks.

## Checks to run (read-only) and 2026-12-23 verified results

Output: `X:\2627\June\SHELL GRAPHICS Pvt. Ltd\FROOTOLA CHOCO GOAL\Kreativ Files\FROOTOLA CHOCO GOAL _processed.pdf`
(22,356,236 B, SHA-256 `74D8A1A579A3879C0A615829F66279BA74B04EB39A3DF8D3DC53E83B8A1494DA`,
unchanged after the session).
Reference compared: artist artwork `FROOTOLA CHOCO GOAL .pdf` opened in the same
Acrobat session.

| # | Action list (Acrobat tree path) | Output result | Artist reference result |
|---|---|---|---|
| 1 | `Prepress > Check Ink Coverage (305%)` | No errors or warnings | not run |
| 2 | `Color > Check for Rich Black (K 85%, TAC 280%)` | No errors or warnings | not run |
| 3 | `Pantone > Check PANTONE Spot Colors against PANTONE+ Solid Coated v3 (CMYK)` | 4 warnings: alternate colour values of `PANTONE 265 C` (68x, 649x combined) and `PANTONE Orange 021 C` (200x, 66x combined) differ from PANTONE+ Solid Coated v3 (CMYK) library | same 4-warning class (different object counts) |
| 4 | `Prepress > Check for Complex Pages (over 5,000 Nodes)` | 1 warning: page has >= 5000 nodes (expected for a full imposition sheet) | same warning |
| 5 | `Bleed > Check for 3mm Page Bleed - 75% Sensitivity` | 1 warning: page does not have enough bleed | 1 error (Bleed box not defined) + 1 warning |
| 6 | `Fonts > Check for Live Type (Text Maybe Outlined)` | 1 informational warning: no live type found (text is outlined) | not run |

Interpretation of the warnings (expected, not defects of the Forge pass):

- Pantone warnings: the Forge output intentionally preserves the original
  DeviceN/Separation colour spaces and their alternate values exactly as in
  the source artwork. PitStop compares them to the PANTONE+ v3 library and
  reports differences; the artist reference produces the same warnings. No
  remapping is performed on press output.
- Complex Pages: the single-page all-separations artwork has > 5,000 vector
  nodes; the reference triggers the same warning. Informational for
  printability; output opens and renders in Acrobat.
- 3mm Page Bleed: the Forge output carries a 5 mm BleedBox on 1050x550 trim
  in 1066x566 media, which is less than the generic 3 mm-per-side check
  expectation for this artboard; the reference is worse (no BleedBox at all).
- Live Type: all text is outlined/converted to paths; warning is informational.

Do **not** run these on the live output (editing actions):
`Ensure Trapped Flag Set`, `Ensure Line weight`, `Remap all PANTONE Spot Colors to ...`,
`Convert ...`, `Make ...`, `Generate ...`, `Rasterize ...`, `Set ...`,
`Combine ...`. During testing, selecting/ensuring `Ensure Trapped Flag Set`
caused the PieceInfo dialog and was aborted with Cancel; the document was not
saved and the hash remained unchanged.

## Evidence saved

- `C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports\FP-2026-0003039.separation-report.json`
  and `.txt` - script verification (8/8 expected seals, `/ForgePlate` 0,
  root XMP ModifyDate = source artwork mtime `2026-06-23T09:58:07Z`).
- `C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports\FP-2026-0003039.pitstop-pantone-check.pdf`
  (56,849 B, SHA-256 `5E651CAA73597B3C1AA38393F58D0ACD20E89FD86A6A5F04B668F38535DE90DA`)
  - PitStop Enfocus report exported for the Coated v3 (CMYK) Pantone check.
- `C:\Esko\bg_data_custom_v010\dat\Gravure\Forge\reports\FP-2026-0003039.report.json`
  - Forge worker pass report.

## Notes for automation

- `AcroExch.App` / `AcroExch.PDDoc` COM can open the PDF and report page count
  (used by the script). `Enfocus.PitStop*` COM classes are not registered;
  `AcroPDDoc.App` is not available.
- GUI driving was done with local temp helpers (DPI-aware screenshot + mouse/
  keyboard injection + UI Automation tree lookup) and is not part of the
  product; the Action Lists `TreeItem` names can be read via UI Automation
  when the panel truncates labels.
- Raw byte scanning of the PDF is the reliable way to detect `/Separation`,
  `/DeviceN` and ink names (pypdf object traversal alone misses names in
  compressed object streams); the script handles both raw scan and pypdf
  colour-space parsing.
