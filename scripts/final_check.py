"""Confirm the permlevel leak and the settings defaults."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= 1. Is custom_artwork_approved really populated, or masked?")
try:
    r = fr.get("/api/method/frappe.client.get_value?doctype=Sales%20Order"
               "&fieldname=custom_artwork_approved&filters=" +
               '{"name":"KG2627070283"}')
    print(f"  get_value -> {r}")
except Exception as exc:
    print(f"  get_value -> {str(exc)[:200]}")

print("\n  compare: custom_ink_type via get_value")
try:
    r = fr.get("/api/method/frappe.client.get_value?doctype=Sales%20Order"
               "&fieldname=custom_ink_type&filters=" +
               '{"name":"KG2627070283"}')
    print(f"  get_value -> {r!r}")
except Exception as exc:
    print(f"  get_value -> {str(exc)[:200]}")

print("\n= 2. Does Gravure Job expose it? (recreate briefly)")
SO = "KG2627070283"
fr.insert({"doctype": "Gravure Job", "so_number": SO, "sales_order": SO})
doc = fr.get_doc("Gravure Job", SO)
print(f"  Gravure Job.artwork_approved = {doc.get('artwork_approved')!r}")
print(f"  Gravure Job.job_name         = {doc.get('job_name')!r}")
fr.delete_doc("Gravure Job", SO)
print(f"  (test record removed, count={fr.get_count('Gravure Job')})")

print("\n= 3. Gravure Settings after set_value")
s = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
for k in ("nas_root", "allowed_root_name", "worker_poll_seconds",
          "ae_hotfolder", "ae_ticket", "navigator_hotfolder", "rules_verified"):
    print(f"  {k:22} = {s.get(k)!r}")

print("\n= 4. Final object inventory")
for dt in ("Gravure Job", "Gravure Param", "Gravure File", "Gravure Stage", "Gravure Settings"):
    try:
        d = fr.get(f"/api/resource/DocType/{dt.replace(' ', '%20')}")
        print(f"  {dt:20} fields={len(d['fields']):3} custom={d.get('custom')} "
              f"istable={d.get('istable')} issingle={d.get('issingle')} module={d.get('module')}")
    except Exception as exc:
        print(f"  {dt:20} MISSING {exc}")
print(f"  Workflow 'Gravure Prepress' active = {fr.get('/api/resource/Workflow/Gravure%20Prepress').get('is_active')}")
roles = fr.get_list("Role", ["name"], [["name", "like", "Gravure %"]], limit=0)
print(f"  Gravure roles: {len(roles)} -> {', '.join(r['name'] for r in roles)}")
