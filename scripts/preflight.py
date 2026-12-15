"""Pre-flight: what is already in place, and what still needs a human."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= 1. Gravure Settings (drives the worker)")
s = fr.get("/api/resource/Gravure%20Settings/Gravure%20Settings")
for k in ("erp_url", "nas_root", "allowed_root_name", "worker_enabled",
          "worker_poll_seconds", "worker_last_seen", "worker_host",
          "worker_version", "ae_enabled", "ae_host", "ae_ticket",
          "navigator_enabled", "rules_verified"):
    print(f"  {k:22} = {s.get(k)!r}")

print("\n= 2. Gravure Job permissions (who can create a job)")
meta = fr.get("/api/resource/DocType/Gravure%20Job")
for p in meta.get("permissions", []):
    print(f"  {p['role']:20} read={p.get('read')} write={p.get('write')} "
          f"create={p.get('create')} delete={p.get('delete')}")

print("\n= 3. Users holding Gravure roles")
try:
    rows = fr.get_list("Has Role", ["parent", "role"],
                       [["role", "like", "Gravure %"]], limit=0)
    if rows:
        for r in rows:
            print(f"  {r['parent']:40} {r['role']}")
    else:
        print("  (none - no user has a Gravure role yet)")
except Exception as exc:
    print(f"  cannot read Has Role: {str(exc)[:160]}")

print("\n= 4. Workflow transition that matters")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
for t in wf["transitions"]:
    if t["action"] == "Create Folders":
        print(f"  [{t['action']}] {t['state']} -> {t['next_state']}  "
              f"allowed role = {t['allowed']!r}")
        print(f"  condition      = {t.get('condition')!r}")

print("\n= 5. Jobs currently waiting for a folder")
rows = fr.get_list("Gravure Job", ["name", "customer", "workflow_state", "job_folder"],
                   limit=0)
for j in rows:
    print(f"  {j['name']:18} {j['workflow_state']:16} folder={j['job_folder']!r} "
          f"customer={j['customer']!r}")
if not rows:
    print("  (none)")
