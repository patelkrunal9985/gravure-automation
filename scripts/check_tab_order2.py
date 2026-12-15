import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = meta["fields"]
for i, f in enumerate(fields):
    if f["fieldtype"] in ("Tab Break", "Section Break"):
        print(f"[{i}] {f['fieldtype']:12} | {f['fieldname']:25} | label={str(f.get('label') or '')[:40]!r}")
    elif f["fieldname"] in ("files_upload_panel", "files", "parameters", "tab_files", "tab_stages", "tab_parameters", "tab_details"):
        print(f"[{i}] {f['fieldtype']:12} | {f['fieldname']:25} | label={str(f.get('label') or '')[:30]!r}")
