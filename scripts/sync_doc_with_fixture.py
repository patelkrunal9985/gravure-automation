"""Sync live Gravure Job DocType with fixture field_order."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"

# Fixture field_order (from gravure_job.json)
FIXTURE_ORDER = [
    "sb_so", "sales_order", "so_number", "customer", "item_description", "qty", "order_date", "substrate",
    "sb_cyl", "screen_ruling", "cell_depth", "cell_angle", "wall_angle", "cell_shape", "cylinder_dia", "copper_thickness",
    "sb_pol", "trap_width", "choke", "mirror", "eye_mark", "resolution", "rip_folder",
    "sb_folder", "job_folder",
    "sb_prov", "provenance",
    "sb_files", "files", "sb_files_upload", "files_upload_panel",
    "sb_stages", "stages"
]

# Add missing fields that exist in live DocType but not in fixture
# (we need to preserve all custom fields we've added)
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
live_fields = {f["fieldname"]: f for f in meta["fields"]}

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
    if f["fieldname"] in ("tab_files", "files", "sb_files_upload", "files_upload_panel", "tab_params", "sb_prov", "sb_files"):
        print(f"[{i}] {f['fieldname']:25} | {f['fieldtype']:12}")

print(f"\nTotal fields: {len(new_fields)}")
print(f"Upload panel in order: {'files_upload_panel' in [f['fieldname'] for f in new_fields]}")

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields, "field_order": FIXTURE_ORDER})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
