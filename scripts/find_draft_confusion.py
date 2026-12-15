"""Find every place a 'Draft' could be showing up, and add the state column."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= is there a DocType called 'Graphics Work'?")
try:
    meta = fr.get("/api/resource/DocType/Graphics%20Work")
    print(f"  yes — module={meta.get('module')} custom={meta.get('custom')} "
          f"is_submittable={meta.get('is_submittable')}")
    rows = fr.get_list("Graphics Work", ["name"], limit=0)
    print(f"  records: {len(rows)} -> {[r['name'] for r in rows][:10]}")
except Exception as exc:
    print(f"  no / not readable: {str(exc)[:120]}")

print("\n= workflows on this site")
for w in fr.get_list("Workflow", ["name", "document_type", "is_active"], limit=0):
    print(f"  {w['name']:22} doctype={w['document_type']:18} active={w['is_active']}")

print("\n= Gravure Prepress: the state at which a folder gets created")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
for t in wf["transitions"]:
    if t["action"] == "Create Folders":
        print(f"  action    : {t['action']}")
        print(f"  from      : {t['state']}   <-- folder is created WHILE in this state")
        print(f"  to        : {t['next_state']}")
        print(f"  allowed   : {t['allowed']}")
        print(f"  condition : {t.get('condition')}")

print("\n= add workflow_state to the Gravure Job list view")
meta = fr.get("/api/resource/DocType/Gravure%20Job")
fields = meta["fields"]
names = [f["fieldname"] for f in fields]
if "workflow_state" not in names:
    print("  workflow_state is NOT a field on the DocType — cannot be a column.")
    print("  (the form still shows it as the pill next to the title)")
else:
    changed = False
    for f in fields:
        if f["fieldname"] == "workflow_state" and not f.get("in_list_view"):
            f["in_list_view"] = 1
            f["columns"] = 2
            changed = True
    if changed:
        fr.update("DocType", "Gravure Job", {"fields": fields})
        after = fr.get("/api/resource/DocType/Gravure%20Job")
        print("  written. columns now:",
              [f["fieldname"] for f in after["fields"] if f.get("in_list_view")])
    else:
        print("  already a column")
