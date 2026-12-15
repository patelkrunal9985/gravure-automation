"""Prove the gate both ways, on a throwaway record. User's job untouched."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

TMP_SO = "KG2627070283"


def try_action(name, action, state):
    try:
        fr.post("/api/method/frappe.model.workflow.apply_workflow", {
            "doc": json.dumps({"doctype": "Gravure Job", "name": name, "workflow_state": state}),
            "action": action,
        })
        return True, ""
    except fr.FrappeError as exc:
        return False, str(exc.message)[:160]


if fr.exists("Gravure Job", TMP_SO):
    fr.delete_doc("Gravure Job", TMP_SO)

print("= setup: throwaway Gravure Job for", TMP_SO)
fr.insert({"doctype": "Gravure Job", "sales_order": TMP_SO})
d = fr.get_doc("Gravure Job", TMP_SO)
print(f"  name={d.get('name')!r} (must equal the Sales Order)")
print(f"  workflow_state={d.get('workflow_state')!r} job_folder={d.get('job_folder')!r}")

print("\n= A. job_folder EMPTY -> 'Create Folders' must be refused")
ok, msg = try_action(TMP_SO, "Create Folders", d.get("workflow_state"))
print(f"  allowed={ok}  {msg}")
state_a = fr.get_doc("Gravure Job", TMP_SO).get("workflow_state")
print(f"  state after = {state_a!r}")

print("\n= B. job_folder SET -> 'Create Folders' must be allowed")
fr.update("Gravure Job", TMP_SO, {"job_folder": "/tmp/__gate_test_only__"})
ok2, msg2 = try_action(TMP_SO, "Create Folders", state_a)
print(f"  allowed={ok2}  {msg2}")
d2 = fr.get_doc("Gravure Job", TMP_SO)
print(f"  state after = {d2.get('workflow_state')!r}")

print("\n= cleanup")
fr.delete_doc("Gravure Job", TMP_SO)
print(f"  deleted {TMP_SO}; remaining Gravure Jobs = {fr.get_list('Gravure Job', ['name'], limit=0)}")

print("\n= conclusion")
if (not ok) and ok2:
    print("  GATE WORKS: refused with no folder, allowed once a path exists.")
else:
    print(f"  GATE NOT PROVEN: refused={not ok}, allowed-after-set={ok2}")
