"""Reorder fields array to put files_upload_panel in Files tab."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Job"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])

# Find current indices
idx_files = next(i for i, f in enumerate(fields) if f["fieldname"] == "files")
idx_tab_params = next(i for i, f in enumerate(fields) if f["fieldname"] == "tab_params")
idx_upload = next(i for i, f in enumerate(fields) if f["fieldname"] == "files_upload_panel")

print(f"Current indices:")
print(f"  files: {idx_files}")
print(f"  tab_params: {idx_tab_params}")
print(f"  files_upload_panel: {idx_upload}")

if idx_upload > idx_files and idx_upload < idx_tab_params:
    print("Already in correct position")
    sys.exit(0)

# Move files_upload_panel to be right after files (index idx_files + 1)
upload_field = fields.pop(idx_upload)
fields.insert(idx_files + 1, upload_field)

# Verify new positions
new_idx_files = next(i for i, f in enumerate(fields) if f["fieldname"] == "files")
new_idx_upload = next(i for i, f in enumerate(fields) if f["fieldname"] == "files_upload_panel")
new_idx_tab_params = next(i for i, f in enumerate(fields) if f["fieldname"] == "tab_params")

print(f"\nNew indices:")
print(f"  files: {new_idx_files}")
print(f"  files_upload_panel: {new_idx_upload}")
print(f"  tab_params: {new_idx_tab_params}")

if APPLY:
    fr.update("DocType", DT, {"fields": fields})
    print("\nApplied")
else:
    print("\nDry run - re-run with --apply")
