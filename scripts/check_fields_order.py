import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = meta["fields"]
for i, f in enumerate(fields):
    if f["fieldname"] in ("tab_files", "files_upload_panel", "files", "tab_params", "sb_prov"):
        print(f"[{i}] {f['fieldname']:25} | {f['fieldtype']:12}")
