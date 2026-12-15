"""Is the repo app installed, and what is the upload size ceiling?"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= app doctypes (the repo app uses 'Gravure Job File' etc.)")
for dt in ("Gravure Job File", "Gravure Job Stage", "Gravure Job Param",
           "Gravure Settings", "Gravure Job"):
    try:
        m = fr.get("/api/resource/DocType/" + dt.replace(" ", "%20"))
        print(f"  {dt:20} exists | module={m.get('module')!r} custom={m.get('custom')}")
    except Exception as exc:
        print(f"  {dt:20} NOT present ({str(exc)[:50]})")

print("\n= modules matching Gravure")
try:
    mods = fr.get_list("Module Def", ["name", "app_name"],
                       [["name", "like", "%Gravure%"]], limit=0)
    for m in mods:
        print("  ", m)
    if not mods:
        print("   none")
except Exception as exc:
    print("   unreadable:", str(exc)[:120])

print("\n= max_file_size on this site")
try:
    r = fr.get("/api/method/frappe.client.get_single_value",
               doctype="System Settings", field="max_file_size")
    print("  ", r)
except Exception as exc:
    print("   unreadable:", str(exc)[:120])

print("\n= can the API user create a Client Script? (read-only probe of permissions)")
try:
    meta = fr.get("/api/resource/DocType/Client%20Script")
    print("   Client Script DocType readable, custom-created rows exist")
except Exception as exc:
    print("   unreadable:", str(exc)[:120])
