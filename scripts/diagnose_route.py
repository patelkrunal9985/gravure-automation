"""Diagnose why /app/gravure-job 404s."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= 1. DocType record — routing-relevant flags")
d = fr.get("/api/resource/DocType/Gravure%20Job")
keys = [
    "name", "module", "custom", "istable", "issingle", "is_virtual", "is_tree",
    "autoname", "naming_rule", "editable_grid", "engine", "in_create",
    "read_only", "is_submittable", "allow_rename", "track_changes",
    "documentation", "modified", "creation",
]
for k in keys:
    if k in d:
        print(f"  {k:18} = {d[k]!r}")

print("\n= 2. Does the server agree the meta is loadable?")
try:
    meta = fr.get("/api/method/frappe.client.get_meta?doctype=Gravure%20Job")
    print(f"  get_meta OK — name={meta.get('name')} fields={len(meta.get('fields', []))}")
except Exception as exc:
    print(f"  get_meta FAIL {str(exc)[:250]}")

print("\n= 3. List endpoint (server side)")
for path in ("/api/method/frappe.client.get_list?doctype=Gravure%20Job&limit_page_length=1",
             "/api/method/frappe.client.get_count?doctype=Gravure%20Job"):
    try:
        print(f"  OK   {path.split('?')[0].split('/')[-1]:12} -> {fr.get(path)}")
    except Exception as exc:
        print(f"  FAIL {path.split('?')[0].split('/')[-1]:12} -> {str(exc)[:180]}")

print("\n= 4. Permissions actually stored")
for p in d.get("permissions", []):
    print(f"  {p['role']:20} read={p.get('read')} write={p.get('write')} "
          f"create={p.get('create')} permlevel={p.get('permlevel')}")

print("\n= 5. Is it reachable from a workspace / sidebar module?")
print(f"  module '{d.get('module')}' exists in Module Def: "
      f"{fr.exists('Module Def', d.get('module'))}")

print("\n= 6. Clear cache (System Manager)")
try:
    r = fr.post("/api/method/frappe.clear_cache")
    print(f"  clear_cache -> {str(r)[:120]}")
except Exception as exc:
    print(f"  clear_cache FAIL {str(exc)[:250]}")

print("\n= 7. Re-read meta after cache clear")
try:
    meta = fr.get("/api/method/frappe.client.get_meta?doctype=Gravure%20Job")
    print(f"  get_meta OK — fields={len(meta.get('fields', []))}")
except Exception as exc:
    print(f"  get_meta FAIL {str(exc)[:250]}")
