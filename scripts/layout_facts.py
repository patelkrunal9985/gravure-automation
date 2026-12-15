"""Read-only facts needed to lay out the Gravure Job form without guessing.

1. How does a real ERPNext DocType order Section Break vs Tab Break?
   (tells us whether content before the first Tab Break renders at all)
2. Does Gravure Settings hold an AE ticket name we can fetch_from?
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402


def show(title, doctype):
    print(f"\n=== {title} ({doctype})")
    meta = fr.get("/api/resource/DocType/" + doctype.replace(" ", "%20"))
    print(f"fields: {len(meta['fields'])}")
    for i, f in enumerate(meta["fields"][:26], 1):
        ft = f["fieldtype"]
        marker = ""
        if ft in ("Tab Break", "Section Break", "Column Break"):
            marker = " <<<"
        print(f"{i:3} {f['fieldname']:26} {ft:14} "
              f"label={str(f.get('label') or '')[:26]!r} "
              f"hidden={f.get('hidden', 0)}"
              f"{marker}")
    return meta


show("Sales Order (ERPNext core) — first 26 fields", "Sales Order")

print("\n=== every Tab Break in Sales Order, with the field before it")
so = fr.get("/api/resource/DocType/Sales%20Order")
for i, f in enumerate(so["fields"]):
    if f["fieldtype"] == "Tab Break":
        prev = so["fields"][i - 1] if i else None
        print(f"  {f['fieldname']:22} label={f.get('label')!r:20} "
              f"preceded by {prev['fieldname'] if prev else None} "
              f"({prev['fieldtype'] if prev else None})")

print("\n=== Gravure Settings fields")
gs = show("Gravure Settings", "Gravure Settings")
print("\nAE-related fields on Gravure Settings:")
for f in gs["fields"]:
    fn = f["fieldname"]
    if "ae" in fn.lower() or "ticket" in fn.lower() or "esko" in fn.lower():
        print(f"  {fn:24} {f['fieldtype']:10} label={f.get('label')!r}")
print("ALL fieldnames:")
print("  " + ", ".join(f["fieldname"] for f in gs["fields"]))
