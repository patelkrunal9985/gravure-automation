"""Fix: Make file table and upload panel stack vertically (not side by side)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"

# The issue: files (Table) and files_upload_panel (HTML) are in same column.
# Fix: Add Column Break before files_upload_panel to force new row.
# Correct fixture order with Column Break before upload panel
# stages appears only ONCE (in Stages tab)
FIXTURE_ORDER = [
    "sb_so", "sales_order", "so_number", "customer", "item_description", "qty", "order_date", "substrate",
    "sb_cyl", "screen_ruling", "cell_depth", "cell_angle", "wall_angle", "cell_shape", "cylinder_dia", "copper_thickness",
    "sb_pol", "trap_width", "choke", "mirror", "eye_mark", "resolution", "rip_folder",
    "sb_folder", "job_folder",
    "sb_prov", "provenance",
    "tab_stages", "sb_stages", "stages",
    "tab_files", "sb_files", "files", "cb_files_upload", "files_upload_panel",
    "tab_params", "sb_params"
]

meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
live_fields = {f["fieldname"]: f for f in meta["fields"]}

# Ensure all tab breaks exist
if "tab_stages" not in live_fields:
    live_fields["tab_stages"] = {"fieldname": "tab_stages", "fieldtype": "Tab Break", "label": "Stages"}
if "tab_files" not in live_fields:
    live_fields["tab_files"] = {"fieldname": "tab_files", "fieldtype": "Tab Break", "label": "Files"}
if "tab_params" not in live_fields:
    live_fields["tab_params"] = {"fieldname": "tab_params", "fieldtype": "Tab Break", "label": "Parameters"}
if "sb_params" not in live_fields:
    live_fields["sb_params"] = {"fieldname": "sb_params", "fieldtype": "Section Break", "label": "", "collapsible": 0}
# Add column break for upload panel
if "cb_files_upload" not in live_fields:
    live_fields["cb_files_upload"] = {"fieldname": "cb_files_upload", "fieldtype": "Column Break", "label": "", "collapsible": 0}

# Build new fields array with correct idx
new_fields = []
for i, name in enumerate(FIXTURE_ORDER):
    if name in live_fields:
        f = dict(live_fields[name])
        f["idx"] = i + 1
        new_fields.append(f)

# Add any remaining live fields
for f in meta["fields"]:
    if f["fieldname"] not in FIXTURE_ORDER:
        new_fields.append(f)

# Verify
for i, f in enumerate(new_fields):
    if f["fieldname"] in ("tab_stages", "tab_files", "tab_params", "sb_stages", "sb_files", "sb_params", "files", "cb_files_upload", "files_upload_panel", "stages"):
        print(f"[{i}] {f['fieldname']:25} | idx={f.get('idx')} | {f['fieldtype']:12}")

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
