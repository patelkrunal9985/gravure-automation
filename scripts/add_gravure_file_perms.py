"""Add DocPerm entries for Gravure File so the worker can read/write it.

The worker accesses Gravure File directly via API (not through Gravure Job),
so it needs its own DocPerm entries.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

# Roles that should have access to Gravure File
ROLES = {
    "Gravure Worker": {"read": 1, "write": 1, "create": 1, "delete": 0},
    "Gravure Intake": {"read": 1, "write": 1, "create": 1, "delete": 0},
    "Gravure CS": {"read": 1, "write": 1, "create": 1, "delete": 0},
    "Gravure Prepress": {"read": 1, "write": 1, "create": 1, "delete": 0},
    "Gravure QC": {"read": 1, "write": 1, "create": 1, "delete": 0},
    "Gravure Viewer": {"read": 1, "write": 0, "create": 0, "delete": 0},
    "System Manager": {"read": 1, "write": 1, "create": 1, "delete": 1},
}

print("Adding DocPerm for Gravure File:")
for role, perms in ROLES.items():
    print(f"  {role:25} r={perms['read']} w={perms['write']} c={perms['create']} d={perms['delete']}")

if not APPLY:
    print("\nDry run - re-run with --apply")
    sys.exit(0)

for role, perms in ROLES.items():
    try:
        fr.insert({
            "doctype": "DocPerm",
            "parent": "Gravure File",
            "parenttype": "DocType",
            "parentfield": "permissions",
            "role": role,
            "read": perms["read"],
            "write": perms["write"],
            "create": perms["create"],
            "delete": perms["delete"],
        })
        print(f"  Added: {role}")
    except Exception as exc:
        if "Duplicate" in str(exc) or "already exists" in str(exc):
            print(f"  Exists: {role}")
        else:
            print(f"  ERROR {role}: {exc}")

print("\nDone")
