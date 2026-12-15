"""Force reorder with both fields and field_order."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])
field_order = list(meta.get("field_order") or [])

# Build new order: move files_upload_panel right after files
new_fields = []
for f in fields:
    if f["fieldname"] == "files_upload_panel":
        continue
    new_fields.append(f)
    if f["fieldname"] == "files":
        upload_field = next(f for f in fields if f["fieldname"] == "files_upload_panel")
        new_fields.append(upload_field)

# Also update field_order to match
new_field_order = [f["fieldname"] for f in new_fields]

# Verify
for i, f in enumerate(new_fields):
    if f["fieldname"] in ("tab_files", "files_upload_panel", "files", "tab_params", "sb_prov"):
        print(f"[{i}] {f['fieldname']:25} | {f['fieldtype']:12}")

print(f"\nfield_order includes upload_panel: {'files_upload_panel' in new_field_order}")

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields, "field_order": new_field_order})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
