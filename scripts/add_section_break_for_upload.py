"""Add Section Break to contain upload panel within Files tab."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])

# Find files_upload_panel index
idx_upload = next(i for i, f in enumerate(fields) if f["fieldname"] == "files_upload_panel")

# Check if there's already a Section Break right before it
if idx_upload > 0 and fields[idx_upload - 1]["fieldtype"] == "Section Break":
    print("Section Break already exists before upload panel")
    sys.exit(0)

# Create Section Break to contain upload panel in Files tab
section_break = {
    "fieldname": "sb_files_upload",
    "fieldtype": "Section Break",
    "label": "",
    "collapsible": 0,
    "print_hide": 1,
}

# Insert section break right before files_upload_panel
fields.insert(idx_upload, section_break)

# Verify
for i, f in enumerate(fields):
    if f["fieldname"] in ("tab_files", "files", "files_upload_panel", "sb_files_upload", "tab_params"):
        print(f"[{i}] {f['fieldname']:25} | {f['fieldtype']:12}")

if APPLY:
    fr.update("DocType", DT, {"fields": fields})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
