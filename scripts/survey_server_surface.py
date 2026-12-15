"""Is there a server-side Python surface, and where would uploaded bytes live?"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= installed apps on the site")
try:
    apps = fr.get(
        "/api/method/frappe.client.get_list",
        params={
            "doctype": "Installed Application",
            "fields": json.dumps(["app_name", "app_version", "branch"]),
            "limit_page_length": 0,
        },
    )
    rows = apps.get("message") or apps.get("data") or apps
    for a in rows:
        print(f"    {a.get('app_name'):28} {a.get('app_version')}")
except Exception as exc:
    print("    unreadable:", str(exc)[:140])

print("\n= File DocType: fields we would rely on")
m = fr.get("/api/resource/DocType/File")
names = [f["fieldname"] for f in m["fields"]]
for want in ("content_hash", "file_size", "file_url", "is_private",
             "attached_to_doctype", "attached_to_name", "file_name", "folder"):
    print(f"    {want:22} present={want in names}")

print("\n= Client Script (browser JS - different DocType from Server Script)")
try:
    cs = fr.get_list("Client Script", ["name", "dt", "enabled"], limit=0)
    print("    readable, rows:", len(cs))
    for c in cs[:6]:
        print("     ", c)
except Exception as exc:
    print("    NOT readable:", str(exc)[:140])

print("\n= Server Script - confirm it is still unusable")
try:
    ss = fr.get_list("Server Script", ["name", "script_type", "disabled"], limit=5)
    print("    readable, rows:", len(ss))
    for s in ss:
        print("     ", s)
except Exception as exc:
    print("    NOT readable:", str(exc)[:140])

print("\n= upload size limit")
try:
    r = fr.get("/api/method/frappe.client.get_single_value",
               params={"doctype": "System Settings", "field": "max_file_size"})
    print("    max_file_size =", r)
except Exception as exc:
    print("    unreadable:", str(exc)[:120])

print("\n= Gravure File options exactly as stored")
fm = fr.get("/api/resource/DocType/Gravure%20File")
for f in fm["fields"]:
    if f["fieldtype"] == "Select":
        print(f"    {f['fieldname']}: options={f.get('options')!r}")

print("\n= is 'files' grid read-only on Gravure Job?")
gj = fr.get("/api/resource/DocType/Gravure%20Job")
for f in gj["fields"]:
    if f["fieldtype"] == "Table":
        print(f"    {f['fieldname']:14} read_only={f.get('read_only')}")
