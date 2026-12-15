"""Fix field_order with tab breaks in correct positions."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"

# Complete field_order with tab breaks in correct positions
FIXTURE_ORDER = [
    "sb_so", "sales_order", "so_number", "customer", "item_description", "qty", "order_date", "substrate",
    "sb_cyl", "screen_ruling", "cell_depth", "cell_angle", "wall_angle", "cell_shape", "cylinder_dia", "copper_thickness",
    "sb_pol", "trap_width", "choke", "mirror", "eye_mark", "resolution", "rip_folder",
    "sb_folder", "job_folder",
    "sb_prov", "provenance",
    "sb_files", "files", "sb_files_upload", "files_upload_panel",
    "tab_files",  # Files tab
    "tab_params",  # Parameters tab
    "sb_stages", "stages"
]

# Add missing tab breaks that exist in live DocType
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
live_fields = {f["fieldname"]: f for f in meta["fields"]}

# Ensure tab_files and tab_params exist in live fields
if "tab_files" not in live_fields:
    live_fields["tab_files"] = {"fieldname": "tab_files", "fieldtype": "Tab Break", "label": "Files"}
if "tab_params" not in live_fields:
    live_fields["tab_params"] = {"fieldname": "tab_params", "fieldtype": "Tab Break", "label": "Parameters"}

# Build new fields array in fixture order, preserving all live fields
new_fields = []
for name in FIXTURE_ORDER:
    if name in live_fields:
        new_fields.append(live_fields[name])

# Add any live fields not in fixture order (custom fields we added)
for f in meta["fields"]:
    if f["fieldname"] not in FIXTURE_ORDER:
        new_fields.append(f)

# Verify
for i, f in enumerate(new_fields):
    if f["fieldname"] in ("tab_files", "files", "sb_files_upload", "files_upload_panel", "tab_params", "sb_prov", "sb_files", "sb_stages"):
        print(f"[{i}] {f['fieldname']:25} | {f['fieldtype']:12}")

print(f"\nTotal fields: {len(new_fields)}")
print(f"Upload panel in order: {'files_upload_panel' in [f['fieldname'] for f in new_fields]}")
print(f"tab_files in order: {'tab_files' in [f['fieldname'] for f in new_fields]}")
print(f"tab_params in order: {'tab_params' in [f['fieldname'] for f in new_fields]}")

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields, "field_order": FIXTURE_ORDER})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
