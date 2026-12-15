import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

s = fr.get("/api/resource/DocType/Gravure%20Settings")
order = s.get("field_order", [])
print("field_order around NAS section:")
for i, name in enumerate(order):
    if name in ("sb_nas", "nas_root", "allowed_root_name", "nas_smb_root", "file_upload_enabled", "sb_worker"):
        print(f"  [{i}] {name}")
