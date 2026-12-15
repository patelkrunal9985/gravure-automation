import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
for f in meta["fields"]:
    if f["fieldname"] in ("provenance", "stages", "sb_prov", "sb_stages", "tab_params", "sb_params"):
        print(f"{f['fieldname']:25} | {f['fieldtype']:12} | idx={f.get('idx')}")
