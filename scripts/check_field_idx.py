import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

s = fr.get("/api/resource/DocType/Gravure%20Settings")
fields = s["fields"]
for f in fields:
    if f["fieldname"] in ("nas_root", "allowed_root_name", "nas_smb_root", "file_upload_enabled", "sb_nas", "sb_worker"):
        print(f"  {f['fieldname']:25} | idx={f.get('idx')} | type={f['fieldtype']}")
