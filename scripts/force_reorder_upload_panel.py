"""Force reorder fields array for files_upload_panel."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])

# Build new order: move files_upload_panel right after files
new_fields = []
for f in fields:
    if f["fieldname"] == "files_upload_panel":
        continue  # skip for now
    new_fields.append(f)
    if f["fieldname"] == "files":
        # Insert upload panel right after files
        upload_field = next(f for f in fields if f["fieldname"] == "files_upload_panel")
        new_fields.append(upload_field)

# Verify
for i, f in enumerate(new_fields):
    if f["fieldname"] in ("tab_files", "files_upload_panel", "files", "tab_params", "sb_prov"):
        print(f"[{i}] {f['fieldname']:25} | {f['fieldtype']:12}")

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
