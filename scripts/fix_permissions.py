"""Two permission repairs needed before folder creation can be hands-off.

1. `Gravure Viewer` was created with write/create/delete. A role called Viewer
   must not be able to delete a job. Reduce it to read + report.

2. The worker's API user must be able to run the `Create Folders` workflow
   transition, which is allowed to role `Gravure Intake`. Grant that role,
   preserving every role the user already has.

Dry run by default. Pass --apply to write.

Whatever this prints in "roles after" is the full, exact child table that was
written — nothing is silently dropped.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv
API_USER = "graphics.api@kreativgravures.com"
NEEDED_ROLE = "Gravure Intake"

print("site:", fr.SITE)
print("mode:", "APPLY" if APPLY else "DRY RUN")

# ---------------------------------------------------------------- 1. Viewer
print("\n= 1. Gravure Viewer on Gravure Job")
meta = fr.get("/api/resource/DocType/Gravure%20Job")
perms = meta["permissions"]
viewer = [p for p in perms if p["role"] == "Gravure Viewer"]
if not viewer:
    print("  no Gravure Viewer permission row — nothing to do")
else:
    v = viewer[0]
    print(f"  now : read={v.get('read')} write={v.get('write')} "
          f"create={v.get('create')} delete={v.get('delete')} export={v.get('export')}")
    want = {"read": 1, "report": 1, "write": 0, "create": 0, "delete": 0,
            "export": 0, "share": 0, "import": 0}
    print(f"  want: read=1 report=1 write=0 create=0 delete=0 export=0 share=0")

# --------------------------------------------------------------- 2. API user
print(f"\n= 2. roles on {API_USER}")
user = fr.get(f"/api/resource/User/{API_USER}")
have = [r["role"] for r in (user.get("roles") or [])]
print(f"  now : {have}")
need_add = NEEDED_ROLE not in have
print(f"  want: add {NEEDED_ROLE!r}" if need_add else "  already present — nothing to do")

if not APPLY:
    print("\ndry run — re-run with --apply")
    raise SystemExit(0)

# ---------------------------------------------------------------- write
if viewer:
    for p in perms:
        if p["role"] == "Gravure Viewer":
            p.update(want)
    fr.update("DocType", "Gravure Job", {"permissions": perms})
    check = fr.get("/api/resource/DocType/Gravure%20Job")
    c = [p for p in check["permissions"] if p["role"] == "Gravure Viewer"][0]
    print(f"\n  Viewer after: read={c.get('read')} write={c.get('write')} "
          f"create={c.get('create')} delete={c.get('delete')}")

if need_add:
    rows = list(user.get("roles") or [])
    rows.append({"doctype": "Has Role", "role": NEEDED_ROLE,
                 "parent": API_USER, "parenttype": "User", "parentfield": "roles"})
    fr.update("User", API_USER, {"roles": rows})
    after = fr.get(f"/api/resource/User/{API_USER}")
    got = [r["role"] for r in (after.get("roles") or [])]
    print(f"\n  roles after: {got}")
    if sorted(got) != sorted(have + [NEEDED_ROLE]):
        print("  ERROR: role list does not match what was intended — inspect now")
        raise SystemExit(1)
    print("  preserved every previous role + added the new one")

try:
    fr.post("/api/method/frappe.sessions.clear_cache")
    print("\n  cleared server cache so the new role is visible immediately")
except Exception as exc:
    print(f"\n  could not clear cache automatically ({str(exc)[:90]}) — "
          f"click Setup > Clear Cache once")
