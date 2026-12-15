"""Where exactly are those 20 file rows? Read-only.

Prints every File record in the sample, with the physical/logical location
information that is actually stored: file_url, folder, whether private,
who attached it to what, and when. Also prints the total File count so the
sample size is unambiguous.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

FIELDS = ["name", "file_name", "file_url", "folder", "is_private",
          "file_size", "content_hash", "attached_to_doctype",
          "attached_to_name", "creation", "owner"]

print("site:", fr.SITE)

print("\n= how many File records exist in total?")
try:
    total = fr.get("/api/method/frappe.client.get_count",
                   params={"doctype": "File"})
    print("   total File rows on the site:", total.get("message"))
except Exception as exc:
    print("   count unreadable:", str(exc)[:120])

print("\n= the exact 20 rows Probe A sampled (first page, default order)")
rows = fr.get_list("File", FIELDS, limit=20)
for i, r in enumerate(rows, 1):
    print(f"\n  [{i:2}] {r.get('name')}")
    print(f"       file_name   : {r.get('file_name')}")
    print(f"       file_url    : {r.get('file_url')}")
    print(f"       folder      : {r.get('folder')}")
    print(f"       is_private  : {r.get('is_private')}")
    print(f"       file_size   : {r.get('file_size')}")
    print(f"       content_hash: {r.get('content_hash')}")
    print(f"       attached_to : {r.get('attached_to_doctype')} / {r.get('attached_to_name')}")
    print(f"       created     : {r.get('creation')}  by {r.get('owner')}")

print("\n= distinct file_urls in that sample")
seen = {}
for r in rows:
    u = r.get("file_url")
    seen.setdefault(u, []).append(r.get("name"))
for u, names in seen.items():
    print(f"   {str(u):52} {len(names)} row(s)")

print("\n= any File row created by the API user or in the last day?")
try:
    recent = fr.get_list("File", FIELDS,
                         [["owner", "like", "%graphics.api%"]], limit=10)
    print("   owned by the API user:", len(recent))
    for r in recent:
        print("    ", r.get("name"), r.get("file_url"), r.get("creation"))
except Exception as exc:
    print("   unreadable:", str(exc)[:120])
