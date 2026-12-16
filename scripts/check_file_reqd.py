import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20File")
for f in meta["fields"]:
    if f["fieldname"] in ("filename", "role", "state", "subfolder", "full_path", "sha256"):
        print(f"{f['fieldname']:12} reqd={f.get('reqd')} read_only={f.get('read_only')} "
              f"in_list_view={f.get('in_list_view')} default={f.get('default')!r}")
