import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

s = fr.get("/api/resource/DocType/Gravure%20Settings")
order = s.get("field_order", [])
print(f"field_order length: {len(order)}")
print(f"First 20 entries: {order[:20]}")
print(f"\nDoes 'nas_smb_root' appear? {'nas_smb_root' in order}")
print(f"Does 'file_upload_enabled' appear? {'file_upload_enabled' in order}")
print(f"Does 'sb_nas' appear? {'sb_nas' in order}")
print(f"Does 'nas_root' appear? {'nas_root' in order}")
