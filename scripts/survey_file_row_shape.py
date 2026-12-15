"""What does a Gravure File row actually carry, and could any field be a link?"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= Gravure File fields (all of them)")
m = fr.get("/api/resource/DocType/Gravure%20File")
for f in m["fields"]:
    print(f"  {f['fieldname']:16} {f['fieldtype']:12} "
          f"options={str(f.get('options') or ''):26} "
          f"read_only={f.get('read_only',0)} in_list={f.get('in_list_view',0)}")

print("\n= is there any URL / link / attach field on it?")
linky = [f["fieldname"] for f in m["fields"]
         if f["fieldtype"] in ("Data", "Attach", "Link") or "url" in f["fieldname"].lower()
         or "path" in f["fieldname"].lower()]
print("  candidates:", linky or "none")

print("\n= what does Gravure Job store about the folder?")
gj = fr.get("/api/resource/DocType/Gravure%20Job")
for f in gj["fields"]:
    if f["fieldname"] in ("job_folder", "nas_root", "worker_host"):
        print(f"  {f['fieldname']:14} {f['fieldtype']:10} desc={str(f.get('description') or '')[:60]!r}")

print("\n= Gravure Settings: anything that could serve a file over HTTP?")
s = fr.get("/api/resource/DocType/Gravure%20Settings")
for f in s["fields"]:
    print(f"  {f['fieldname']:26} {f['fieldtype']:10} {str(f.get('options') or '')[:24]}")
