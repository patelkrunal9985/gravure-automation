import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("Workflow State records:", fr.get_count("Workflow State"))
for r in fr.get_list("Workflow State", ["name"], order_by="name asc", limit=0):
    print("   ", r["name"])

meta = fr.get("/api/resource/DocType/Workflow%20State")
print("\nWorkflow State fields:")
for f in meta["fields"]:
    print(f"   {f['fieldname']:24} {f['fieldtype']:16} {f.get('label') or ''}")

print("\nGravure Job exists:", fr.exists("Gravure Job"))
print("Gravure Settings exists:", fr.exists("Gravure Settings"))
for dt in ("Gravure Param", "Gravure File", "Gravure Stage", "Gravure Job", "Gravure Settings"):
    try:
        d = fr.get(f"/api/resource/DocType/{dt.replace(' ', '%20')}")
        print(f"   {dt:20} fields={len(d['fields'])} custom={d.get('custom')} module={d.get('module')} updated={str(d.get('modified'))[:19]}")
    except Exception as exc:
        print(f"   {dt:20} MISSING {exc}")
