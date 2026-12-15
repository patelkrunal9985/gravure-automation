"""Force set field_order on live DocType."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"

FIXTURE_ORDER = [
    "sb_so", "sales_order", "so_number", "customer", "item_description", "qty", "order_date", "substrate",
    "sb_cyl", "screen_ruling", "cell_depth", "cell_angle", "wall_angle", "cell_shape", "cylinder_dia", "copper_thickness",
    "sb_pol", "trap_width", "choke", "mirror", "eye_mark", "resolution", "rip_folder",
    "sb_folder", "job_folder",
    "sb_prov", "provenance",
    "tab_files", "sb_files", "files", "files_upload_panel",
    "tab_params", "sb_stages", "stages"
]

meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
live_fields = {f["fieldname"]: f for f in meta["fields"]}

# Ensure tab breaks exist
if "tab_files" not in live_fields:
    live_fields["tab_files"] = {"fieldname": "tab_files", "fieldtype": "Tab Break", "label": "Files"}
if "tab_params" not in live_fields:
    live_fields["tab_params"] = {"fieldname": "tab_params", "fieldtype": "Tab Break", "label": "Parameters"}

new_fields = []
for name in FIXTURE_ORDER:
    if name in live_fields:
        new_fields.append(live_fields[name])

# Add any remaining live fields
for f in meta["fields"]:
    if f["fieldname"] not in FIXTURE_ORDER:
        new_fields.append(f)

print(f"field_order before: {meta.get('field_order')}")

if APPLY:
    # Update both fields and field_order
    result = fr.update("DocType", DT, {"fields": new_fields, "field_order": FIXTURE_ORDER})
    print(f"Update result: {result}")
    
    # Verify
    meta2 = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
    print(f"field_order after: {meta2.get('field_order')}")
    print("Applied")
else:
    print("Dry run - re-run with --apply")
