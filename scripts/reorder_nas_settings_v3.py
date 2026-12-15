"""Reorder Gravure Settings fields so NAS settings are grouped together.

Sets idx on each field to control display order. Idempotent.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

DT = "Gravure Settings"
meta = fr.get("/api/resource/DocType/" + DT.replace(" ", "%20"))
fields = list(meta["fields"])

# Check current idx for NAS fields
for f in fields:
    if f["fieldname"] in ("nas_root", "allowed_root_name", "nas_smb_root", "file_upload_enabled"):
        print(f"  {f['fieldname']:25} idx={f.get('idx')}")

# Check if already grouped (nas_smb_root idx = allowed_root_name idx + 1)
field_by_name = {f["fieldname"]: f for f in fields}
if (field_by_name["nas_smb_root"].get("idx") == field_by_name["allowed_root_name"].get("idx") + 1 and
    field_by_name["file_upload_enabled"].get("idx") == field_by_name["allowed_root_name"].get("idx") + 2):
    print("\nAlready grouped - nothing to do")
    sys.exit(0)

# Build new order: NAS section fields together, then everything else in original order
nas_fields = ["sb_nas", "nas_root", "allowed_root_name", "nas_smb_root", "file_upload_enabled"]
other_fields = [f for f in fields if f["fieldname"] not in nas_fields]

new_fields = []
for name in nas_fields:
    new_fields.append(field_by_name[name])
new_fields.extend(other_fields)

# Set idx sequentially (1-based)
for i, f in enumerate(new_fields):
    f["idx"] = i + 1

if APPLY:
    fr.update("DocType", DT, {"fields": new_fields})
    print("\nApplied - idx updated, NAS settings grouped together")
else:
    print("\nDry run - re-run with --apply")
