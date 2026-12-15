"""Show Gravure Settings fields and current values."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

m = fr.get("/api/resource/DocType/Gravure%20Settings")
print(f"{'fieldname':26} {'type':12} {'reqd':5} label / options")
print("-" * 100)
for f in m["fields"]:
    opt = f.get("options") or ""
    print(f"{f['fieldname']:26} {f['fieldtype']:12} {str(f.get('reqd', 0)):5} "
          f"{f.get('label')!r}  {opt[:40]!r}")

s = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
print("\nvalues:")
for k, v in s.items():
    if k in ("owner", "creation", "modified", "modified_by", "doctype", "name", "idx",
             "docstatus"):
        continue
    print(f"  {k:26} = {v!r}")
