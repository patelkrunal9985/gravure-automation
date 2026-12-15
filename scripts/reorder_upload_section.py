"""Reorder: files -> sb_files_upload -> files_upload_panel -> tab_params"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])

# Build new order: move sb_files_upload and files_upload_panel right after files
new_fields = []
for f in fields:
    if f["fieldname"] in ("sb_files_upload", "files_upload_panel"):
        continue
    new_fields.append(f)
    if f["fieldname"] == "files":
        # Insert section break then upload panel right after files
        sb = next(f for f in fields if f["fieldname"] == "sb_files_upload")
        up = next(f for f in fields if f["fieldname"] == "files_upload_panel")
        new_fields.append(sb)
        new_fields.append(up)

# Verify
for i, f in enumerate(new_fields):
    if f["fieldname"] in ("tab_files", "files", "sb_files_upload", "files_upload_panel", "tab_params"):
        print(f"[{i}] {f['fieldname']:25} | {f['fieldtype']:12}")

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
