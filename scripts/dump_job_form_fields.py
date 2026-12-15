"""Dump the Gravure Job field order, and the real Sales Order used for the preview."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

m = fr.get("/api/resource/DocType/Gravure%20Job")
print(f"fields: {len(m['fields'])}")
for i, f in enumerate(m["fields"], 1):
    print(f"{i:2} {f['fieldname']:24} {f['fieldtype']:13} "
          f"reqd={f.get('reqd', 0)} ro={f.get('read_only', 0)} "
          f"label={f.get('label')!r}")

print("\n= real values for the preview (Sales Order KG2627070283)")
doc = fr.get_doc("Gravure Job", "KG2627070268")
for k, v in doc.items():
    if k in ("owner", "creation", "modified", "modified_by", "doctype", "name",
             "idx", "docstatus", "stages"):
        continue
    print(f"  {k:24} = {v!r}")
