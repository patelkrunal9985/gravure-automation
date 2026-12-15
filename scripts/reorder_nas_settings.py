"""Reorder Gravure Settings fields so NAS settings are grouped together.

Current:
  sb_nas -> nas_root, allowed_root_name  (top of form)
  ... other sections ...
  nas_smb_root, file_upload_enabled     (bottom of form, after Shop rules)

Target:
  sb_nas -> nas_root, allowed_root_name, nas_smb_root, file_upload_enabled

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
order = list(meta.get("field_order") or [f["fieldname"] for f in fields])

# Find positions
idx_nas_root = next((i for i, f in enumerate(fields) if f["fieldname"] == "nas_root"), None)
idx_allowed = next((i for i, f in enumerate(fields) if f["fieldname"] == "allowed_root_name"), None)
idx_smb = next((i for i, f in enumerate(fields) if f["fieldname"] == "nas_smb_root"), None)
idx_upload = next((i for i, f in enumerate(fields) if f["fieldname"] == "file_upload_enabled"), None)

print("Current positions:")
print(f"  nas_root           : index {idx_nas_root}")
print(f"  allowed_root_name  : index {idx_allowed}")
print(f"  nas_smb_root       : index {idx_smb}")
print(f"  file_upload_enabled: index {idx_upload}")

# Check if already grouped (nas_smb_root right after allowed_root_name)
if idx_smb == idx_allowed + 1 and idx_upload == idx_allowed + 2:
    print("\nAlready grouped - nothing to do")
    sys.exit(0)

# Build new order: remove smb and upload from their current spots,
# insert them right after allowed_root_name
order.remove("nas_smb_root")
order.remove("file_upload_enabled")

insert_at = order.index("allowed_root_name") + 1
order.insert(insert_at, "nas_smb_root")
order.insert(insert_at + 1, "file_upload_enabled")

print(f"\nNew order around NAS section:")
for name in order:
    f = next(x for x in fields if x["fieldname"] == name)
    marker = ""
    if f["fieldtype"] == "Section Break":
        marker = "  <-- Section Break"
    elif f["fieldname"] in ("nas_root", "allowed_root_name", "nas_smb_root", "file_upload_enabled"):
        marker = "  <-- NAS setting"
    print(f"  {name:25} | {f['fieldtype']:12}{marker}")

if APPLY:
    fr.update("DocType", DT, {"fields": fields, "field_order": order})
    print("\nApplied - NAS settings are now grouped")
else:
    print("\nDry run - re-run with --apply")
