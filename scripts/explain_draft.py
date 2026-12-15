"""Why is there no action button on KG2627070268, and what can move it forward?"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

NAME = "KG2627070268"

print("= 1. Field properties that decide editability")
meta = fr.get("/api/resource/DocType/Gravure%20Job")
for f in meta["fields"]:
    if f["fieldname"] in ("job_folder", "ae_ticket", "ae_job_id", "workflow_state",
                          "sales_order", "customer", "job_name"):
        print(f"  {f['fieldname']:16} type={f['fieldtype']:10} read_only={f.get('read_only')} "
              f"reqd={f.get('reqd')} label={f.get('label')!r}")

print("\n= 2. Workflow transitions leaving Draft")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
for t in wf["transitions"]:
    if t["state"] == "Draft":
        print(f"  [{t['action']}] -> {t['next_state']}")
        print(f"     role  = {t['allowed']}")
        print(f"     cond  = {t.get('condition')!r}")

print("\n= 3. Every state and its outgoing actions")
by_state = {}
for t in wf["transitions"]:
    by_state.setdefault(t["state"], []).append(t)
for s in wf["states"]:
    acts = by_state.get(s["state"], [])
    if acts:
        print(f"  {s['state']:20} -> {', '.join(a['action'] for a in acts)}")
    else:
        print(f"  {s['state']:20} -> (terminal, no outgoing action)")

print("\n= 4. The record itself")
d = fr.get_doc("Gravure Job", NAME)
print(f"  name           = {d.get('name')!r}")
print(f"  workflow_state = {d.get('workflow_state')!r}")
print(f"  job_folder     = {d.get('job_folder')!r}")
print(f"  ae_ticket      = {d.get('ae_ticket')!r}")

print("\n= 5. Would the gate pass?")
folder = d.get("job_folder")
print(f"  condition: doc.job_folder not in (None, \"\")")
print(f"  job_folder is {folder!r}  ->  gate {'OPEN' if folder not in (None, '') else 'CLOSED'}")

print("\n= 6. What a real folder path would be (rule-derived, NOT created)")
so = fr.get_doc("Sales Order", NAME)
cust = (so.get("customer_name") or "").strip()
july = "July"
print(f"  customer from Sales Order: {cust!r}")
print(f"  path: /share/KGAUTOMATION/2627/{july}/{cust}/{NAME}/")
print(f"  subfolders: XML, Artpro Approved, Kreativ Files, Customer Files")
