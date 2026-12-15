"""Step 1 probes before building artwork upload.

A. Does this site populate File.content_hash for real uploads?
   If yes, the worker can prove a copy matches before deleting the ERP copy.
   If no, "verified" would only mean "we hashed what we wrote" - and deleting
   on that basis would be a guess.

B. Can the worker's API user delete a File record?
   The delete-after-verified-write step depends on it.

Everything here is read-only.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("site:", fr.SITE)

# ---------------------------------------------------------------- A
print("\n= A. content_hash on real File rows")
rows = fr.get_list("File",
                   ["name", "file_name", "file_url", "file_size",
                    "content_hash", "is_private", "attached_to_doctype"],
                   limit=20)
have = [r for r in rows if (r.get("content_hash") or "").strip()]
print(f"   files sampled      : {len(rows)}")
print(f"   with content_hash  : {len(have)}")
for r in rows[:10]:
    ch = (r.get("content_hash") or "").strip()
    print(f"   {str(r.get('file_name'))[:30]:32} size={str(r.get('file_size')):>9} "
          f"hash={(ch[:16] + '...') if ch else '(EMPTY)':20} "
          f"private={r.get('is_private')}")

print("\n   distinct file_urls among those rows (dedupe implies hashing works):")
urls = {}
for r in rows:
    urls[r.get("file_url")] = urls.get(r.get("file_url"), 0) + 1
for u, n in sorted(urls.items(), key=lambda kv: -kv[1])[:6]:
    print(f"     {str(u):40} used {n}x")

# ---------------------------------------------------------------- B
print("\n= B. the worker's API user and File delete rights")
API_USER = "graphics.api@kreativgravures.com"
try:
    u = fr.get("/api/resource/User/" + API_USER)
    roles = [r["role"] for r in (u.get("roles") or [])]
    print(f"   user enabled : {u.get('enabled')}")
    print(f"   role count   : {len(roles)}")
    for r in roles:
        print(f"     - {r}")
except Exception as exc:
    print("   user unreadable:", str(exc)[:140])
    roles = []

print("\n   DocPerm rows on File (who may delete):")
try:
    perms = fr.get_list("DocPerm", ["role", "read", "write", "create", "delete", "permlevel"],
                        [["parent", "=", "File"]], limit=0)
    for p in perms:
        mark = "  <-- API user has this role" if p["role"] in roles else ""
        print(f"     {p['role']:32} r={p.get('read')} w={p.get('write')} "
              f"c={p.get('create')} d={p.get('delete')} lvl={p.get('permlevel')}{mark}")
    if not perms:
        print("     none readable")
except Exception as exc:
    print("     unreadable:", str(exc)[:140])

print("\n   Custom DocPerm rows on File:")
try:
    cp = fr.get_list("Custom DocPerm", ["role", "read", "write", "create", "delete"],
                     [["parent", "=", "File"]], limit=0)
    for p in cp:
        mark = "  <-- API user has this role" if p["role"] in roles else ""
        print(f"     {p['role']:32} r={p.get('read')} w={p.get('write')} "
              f"c={p.get('create')} d={p.get('delete')}{mark}")
    if not cp:
        print("     none (defaults apply)")
except Exception as exc:
    print("     unreadable:", str(exc)[:140])

# ---------------------------------------------------------------- C prep
print("\n= C. can the API user create a Client Script at all?")
print("   (the client script itself is created and removed by the next step)")
print("   existing Client Script rows on Gravure Job:")
try:
    gj = fr.get_list("Client Script", ["name", "dt", "enabled", "view"],
                     [["dt", "=", "Gravure Job"]], limit=0)
    print("     ", gj or "none")
except Exception as exc:
    print("     unreadable:", str(exc)[:140])

print("\n   Gravure Job permissions by role (who can write = who can upload):")
try:
    perms = fr.get_list("DocPerm", ["role", "read", "write", "create", "delete"],
                        [["parent", "=", "Gravure Job"]], limit=0)
    for p in perms:
        print(f"     {p['role']:24} r={p.get('read')} w={p.get('write')} "
              f"c={p.get('create')} d={p.get('delete')}")
except Exception as exc:
    print("     unreadable:", str(exc)[:140])
