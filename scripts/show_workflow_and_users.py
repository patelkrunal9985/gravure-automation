"""Dump the workflow transitions and who currently holds Gravure roles."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

print("= Gravure Prepress workflow")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
print(f"  active = {wf.get('is_active')}   state field = {wf.get('workflow_state_field')}")
states = [s["state"] for s in wf["states"]]
print(f"  states ({len(states)}): {states}")

print("\n  transitions:")
print(f"  {'action':26} {'from':22} {'to':26} {'allowed':16} condition")
print("  " + "-" * 118)
for t in wf["transitions"]:
    print(f"  {t['action']:26} {t['state']:22} {t['next_state']:26} "
          f"{t['allowed'] or '-':16} {t.get('condition') or ''}")

print("\n= users and their Gravure roles")
try:
    users = fr.get_list("User", ["name", "full_name", "enabled"], limit=0)
    for u in users:
        doc = fr.get(f"/api/resource/User/{u['name']}")
        roles = [r["role"] for r in (doc.get("roles") or [])]
        grav = [r for r in roles if r.startswith("Gravure")]
        flag = "enabled" if u.get("enabled") else "DISABLED"
        print(f"  {u['name']:42} {flag:9} {grav if grav else '(no Gravure role)'}")
except Exception as exc:
    print(f"  cannot read users: {str(exc)[:200]}")
