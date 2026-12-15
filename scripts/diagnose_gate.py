"""Ask Frappe which workflow transitions it actually offers, and why."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

NAME = "KG2627070268"

print("= workflow definition")
wf = fr.get("/api/resource/Workflow/Gravure%20Prepress")
print(f"  active={wf.get('is_active')} field={wf.get('workflow_state_field')}")
for t in wf["transitions"]:
    if t["state"] == "Draft":
        print(f"  Draft --[{t['action']}]--> {t['next_state']}  allowed={t['allowed']!r} "
              f"cond={t.get('condition')!r} self={t.get('allow_self_approval')}")

print("\n= my roles")
u = fr.get("/api/resource/User/graphics.api%40kreativgravures.com")
print("  ", [r.get("role") for r in u.get("roles", [])])

print("\n= get_transitions (server's own view)")
for payload in (
    {"doc": json.dumps({"doctype": "Gravure Job", "name": NAME})},
    {"doc": json.dumps({"doctype": "Gravure Job", "name": NAME, "workflow_state": "Draft"})},
):
    try:
        r = fr.post("/api/method/frappe.model.workflow.get_transitions", payload)
        print(f"  {list(payload['doc'])[:0] or ''}payload keys={list(json.loads(payload['doc']).keys())}")
        print(f"    -> {json.dumps(r)[:400]}")
    except fr.FrappeError as exc:
        print(f"    FAIL {str(exc.message)[:200]}")

print("\n= doc as stored")
d = fr.get_doc("Gravure Job", NAME)
print(f"  name={d.get('name')} state={d.get('workflow_state')!r} folder={d.get('job_folder')!r}")
