"""Reorder Gravure Settings fields so NAS settings are grouped together.

Reorders BOTH the 'fields' array and 'field_order' list.
Idempotent - re-running is a no-op.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Settings"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])
order = list(meta.get("field_order") or [])

# Build field -> index map from current fields array
field_idx = {f["fieldname"]: i for i, f in enumerate(fields)}

idx_nas_root = field_idx.get("nas_root")
idx_allowed = field_idx.get("allowed_root_name")
idx_smb = field_idx.get("nas_smb_root")
idx_upload = field_idx.get("file_upload_enabled")

print("Current positions in fields array:")
for name in ("nas_root", "allowed_root_name", "nas_smb_root", "file_upload_enabled"):
    print(f"  {name:25} index {field_idx.get(name)}")

# Check if already grouped
if idx_smb == idx_allowed + 1 and idx_upload == idx_allowed + 2:
    print("\nAlready grouped - nothing to do")
    sys.exit(0)

# Remove smb and upload from fields
smb_field = next(f for f in fields if f["fieldname"] == "nas_smb_root")
upload_field = next(f for f in fields if f["fieldname"] == "file_upload_enabled")
fields.remove(smb_field)
fields.remove(upload_field)

# Insert right after allowed_root_name
insert_at = field_idx["allowed_root_name"] + 1
fields.insert(insert_at, smb_field)
fields.insert(insert_at + 1, upload_field)

# Rebuild field_order from fields array (so they stay in sync)
new_order = [f["fieldname"] for f in fields]

print(f"\nNew positions in fields array:")
for i, f in enumerate(fields):
    if f["fieldname"] in ("nas_root", "allowed_root_name", "nas_smb_root", "file_upload_enabled"):
        print(f"  [{i}] {f['fieldname']:25} | {f['fieldtype']:12}")

if APPLY:
    fr.update("DocType", DT, {"fields": fields, "field_order": new_order})
    print("\nApplied - NAS settings are now grouped together")
else:
    print("\nDry run - re-run with --apply")
