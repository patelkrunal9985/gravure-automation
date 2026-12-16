import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

s = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
for k in ("nas_root", "allowed_root_name", "nas_smb_root", "worker_host"):
    print(f"{k:20} = {s.get(k)!r}")
