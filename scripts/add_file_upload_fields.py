"""Add the fields the artwork-upload pipeline needs. Idempotent, additive only.

Nothing is renamed, removed or re-ordered destructively. Re-running prints
"already present" and changes nothing.

Gravure File (child table)
  state        options gain 'Pending' (uploaded to ERP, not yet on the NAS)
  subfolder    which fixed folder the worker will use (DERIVED from role)
  uploaded_by  session user who uploaded (audit)
  uploaded_on  when it was uploaded (audit)
  erp_file     the File docname the worker must download
  attempts     how many times the worker has tried
  error        the exact failure the worker got, or empty

Gravure Settings
  nas_smb_root         the same folder as Windows sees it, e.g. \\KREATIV\KGAUTOMATION
  file_upload_enabled  kill switch for the Files panel

Usage:
  python scripts/add_file_upload_fields.py            # dry run
  python scripts/add_file_upload_fields.py --apply
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

APPLY = "--apply" in sys.argv

NEW_STATE_OPTIONS = "\n".join(
    ["Pending", "Received", "Converted", "Generated", "Manual",
     "Superseded", "Missing", "Failed"]
)

FILE_FIELDS = [
    {
        "fieldname": "subfolder",
        "label": "Sub-folder",
        "fieldtype": "Data",
        "read_only": 1,
        "in_list_view": 1,
        "description": "Derived from Role. Never typed.",
    },
    {
        "fieldname": "uploaded_by",
        "label": "Uploaded by",
        "fieldtype": "Data",
        "read_only": 1,
        "in_list_view": 1,
    },
    {
        "fieldname": "uploaded_on",
        "label": "Uploaded on",
        "fieldtype": "Datetime",
        "read_only": 1,
    },
    {
        "fieldname": "erp_file",
        "label": "ERP File id",
        "fieldtype": "Data",
        "read_only": 1,
        "hidden": 1,
        "description": "File docname the worker downloads. Cleared once the "
                       "NAS copy is verified and the ERP copy is deleted.",
    },
    {
        "fieldname": "attempts",
        "label": "Attempts",
        "fieldtype": "Int",
        "read_only": 1,
        "hidden": 1,
        "default": "0",
        "description": "Worker attempt count. Stops retrying at 3.",
    },
    {
        "fieldname": "error",
        "label": "Error",
        "fieldtype": "Small Text",
        "read_only": 1,
        "description": "Exactly what went wrong. Empty means nothing went wrong.",
    },
]

SETTINGS_FIELDS = [
    {
        "fieldname": "nas_smb_root",
        "label": "NAS root as Windows sees it",
        "fieldtype": "Data",
        "description": r"UNC path of the same folder, e.g. \\KREATIV\KGAUTOMATION. "
                       r"Used only to build the 'Open folder' link. Leave empty "
                       r"and the link is withheld rather than guessed.",
        "insert_after": "allowed_root_name",
    },
    {
        "fieldname": "file_upload_enabled",
        "label": "File upload enabled",
        "fieldtype": "Check",
        "default": "1",
        "description": "Off hides the upload panel on every job. Existing files "
                       "and the worker's copy queue are unaffected.",
        "insert_after": "worker_poll_seconds",
    },
]


def patch_doctype(doctype: str, new_fields: list, extra=lambda m: []) -> bool:
    meta = fr.get("/api/resource/DocType/" + doctype.replace(" ", "%20"))
    existing = {f["fieldname"]: f for f in meta["fields"]}
    order = list(meta.get("field_order") or [f["fieldname"] for f in meta["fields"]])

    added, changed = [], []
    fields = list(meta["fields"])
    for spec in new_fields:
        name = spec["fieldname"]
        payload = {k: v for k, v in spec.items() if k != "insert_after"}
        if name in existing:
            # Field exists: report every attribute that would differ.
            for k, v in payload.items():
                if str(existing[name].get(k)) != str(v):
                    changed.append(f"{name}.{k}: {existing[name].get(k)!r} -> {v!r}")
            continue
        fields.append(payload)
        added.append(name)
        anchor = spec.get("insert_after")
        if anchor and anchor in order:
            order.insert(order.index(anchor) + 1, name)
        else:
            order.append(name)

    extra_changes = extra(meta)

    if not (added or changed or extra_changes):
        print(f"  {doctype}: already up to date")
        return False

    print(f"  {doctype}:")
    if added:
        print(f"    add fields : {added}")
    for c in changed:
        print(f"    set        : {c}")
    for c in extra_changes:
        print(f"    set        : {c}")

    if not APPLY:
        return True

    fr.update("DocType", doctype, {"fields": fields, "field_order": order})
    print(f"    applied to {doctype}")
    return True


print("= Gravure File (child table)")
patch_doctype(
    "Gravure File",
    FILE_FIELDS,
    extra=lambda meta: [] if next(
        (f for f in meta["fields"] if f["fieldname"] == "state"), {}
    ).get("options") == NEW_STATE_OPTIONS else [
        "state.options gains 'Pending' (additive; existing values untouched)"
    ],
)

# Apply the state options separately - it is not a new field, so patch_doctype
# cannot express it in the same pass.
if APPLY:
    fmeta = fr.get("/api/resource/DocType/Gravure%20File")
    state_field = next(f for f in fmeta["fields"] if f["fieldname"] == "state")
    if state_field.get("options") != NEW_STATE_OPTIONS:
        state_field["options"] = NEW_STATE_OPTIONS
        fr.update("DocType", "Gravure File", {"fields": fmeta["fields"]})
        print("    applied state options")

print("\n= Gravure Settings")
patch_doctype("Gravure Settings", SETTINGS_FIELDS)

print("\n" + ("APPLIED" if APPLY else "DRY RUN - nothing written. Re-run with --apply"))
