"""Why does the form show only 'Draft'? Check the field and who can see buttons."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

meta = fr.get("/api/resource/DocType/Gravure%20Job")
print("is_submittable:", meta.get("is_submittable"))
print("workflow_state field:", end=" ")
found = False
for f in meta["fields"]:
    if f["fieldname"] == "workflow_state":
        found = True
        print({k: f.get(k) for k in ("fieldtype", "label", "hidden", "read_only",
                                     "in_list_view", "no_copy", "reqd")})
if not found:
    print("NOT DEFINED in the DocType fields")
print("list view columns:",
      [f["fieldname"] for f in meta["fields"] if f.get("in_list_view")])

print("\nwho is offered the workflow buttons (transition allows 'Gravure Intake'):")
for u in fr.get_list("User", ["name", "enabled", "last_login"], limit=0):
    roles = [r["role"] for r in (fr.get("/api/resource/User/" + u["name"]).get("roles") or [])]
    relevant = [r for r in roles if r in ("Gravure Intake", "System Manager", "Administrator")]
    if relevant:
        last = str(u.get("last_login") or "-")[:16]
        print(f"  {u['name']:42} enabled={u.get('enabled')} last_login={last:17} {roles}")
