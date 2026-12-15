"""Add as many settings fields to Gravure Settings as the workflow needs.

Additive only: existing fields keep their names, types and values. New fields
are inserted in a deliberate order so the form reads top-down.

Run with --apply to write. Default is a dry run.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

# fieldname -> (fieldtype, label, options, extra)
NEW = {
    "sb_erp": ("Section Break", "ERP", None, {}),
    "erp_url": ("Data", "ERP URL",
                None, {"description": "The site this worker talks to. The worker "
                                      "logs a warning if it does not match the URL it "
                                      "was started with."}),
    "worker_enabled": ("Check", "Worker enabled", None, {"default": "1"}),
    "worker_version": ("Data", "Worker version", None, {"read_only": 1}),
    "worker_host": ("Data", "Worker host", None, {"read_only": 1}),
    "worker_last_seen": ("Datetime", "Worker last seen", None, {"read_only": 1}),
    "worker_last_error": ("Small Text", "Worker last error", None, {"read_only": 1}),
    "ae_enabled": ("Check", "AE enabled", None, {"default": "0"}),
    "ae_host": ("Data", "AE host", None, {}),
    "ae_api_url": ("Data", "AE API URL", None,
                   {"description": "REST base of the Automation Engine, if used."}),
    "ae_api_user": ("Data", "AE API user", None, {}),
    "ae_api_password": ("Password", "AE API password", None,
                        {"description": "Stored masked. Only the worker reads it."}),
    "ae_smartname_job": ("Data", "SmartName: job id", None, {}),
    "ae_smartname_customer": ("Data", "SmartName: customer", None, {}),
    "navigator_enabled": ("Check", "Navigator enabled", None, {"default": "0"}),
    "navigator_host": ("Data", "Navigator host", None, {}),
}

# The order the form should read in.
ORDER = [
    "sb_erp", "erp_url",
    "sb_nas", "nas_root", "allowed_root_name",
    "sb_worker", "worker_enabled", "worker_poll_seconds",
    "worker_version", "worker_host", "worker_last_seen", "worker_last_error",
    "sb_ae", "ae_enabled", "ae_host", "ae_api_url", "ae_api_user",
    "ae_api_password", "ae_ticket", "ae_hotfolder", "ae_result_folder",
    "ae_smartname_job", "ae_smartname_customer",
    "sb_nav", "navigator_enabled", "navigator_hotfolder", "navigator_host",
    "sb_rules", "rules_verified",
]

print("site:", fr.SITE)
print("mode:", "APPLY" if APPLY else "DRY RUN")

meta = fr.get("/api/resource/DocType/Gravure%20Settings")
existing = {f["fieldname"]: f for f in meta["fields"]}
print(f"\nexisting fields: {len(existing)}")
print("  " + ", ".join(existing))

missing = [k for k in ORDER if k not in existing]
to_add = [k for k in missing if k in NEW]
unknown = [k for k in missing if k not in NEW and k not in existing]
print(f"\nnew fields to create: {len(to_add)}")
for k in to_add:
    print(f"  + {k:24} {NEW[k][0]:14} {NEW[k][1]!r}")
if unknown:
    print(f"\nWARNING: in ORDER but neither existing nor defined: {unknown}")
    raise SystemExit(1)

if not APPLY:
    print("\ndry run — nothing written. Re-run with --apply.")
    raise SystemExit(0)

fields = []
for idx, name in enumerate(ORDER, start=1):
    if name in existing:
        f = dict(existing[name])
    else:
        ftype, label, options, extra = NEW[name]
        f = {"fieldname": name, "fieldtype": ftype, "label": label}
        if options:
            f["options"] = options
        f.update(extra)
    f["idx"] = idx
    fields.append(f)

fr.update("DocType", "Gravure Settings", {
    "fields": fields,
    "field_order": ORDER,
})
print(f"\nWROTE {len(fields)} fields in order")

check = fr.get("/api/resource/DocType/Gravure%20Settings")
print(f"verify: {len(check['fields'])} fields")
print("  " + ", ".join(f["fieldname"] for f in check["fields"]))
