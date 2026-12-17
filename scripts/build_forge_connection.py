#!/usr/bin/env python3
"""Create the Forge connection schema in ERPNext.

Additive for new objects; the only removal is the old, blank AE placeholder
block in Gravure Settings, which is replaced by the Forge section. The script
refuses to touch those placeholders if any of them holds a value.

Creates (idempotent):
  * Forge Action   - child table: action code -> station workflow, suffix, result state
  * Forge Pass     - one row per operator request; the worker queue
  * Gravure Settings -> Forge fields + forge_actions child table + worker heartbeat
  * Gravure Settings -> read-only permission for job roles that lacked it
    (Gravure Imaging, Gravure Viewer) so the Files-tab client script can load
    Forge settings; existing permission rows are preserved.

Default is a dry run. Re-run with --apply to write.

Usage:
    python scripts/build_forge_connection.py
    python scripts/build_forge_connection.py --apply
"""

from __future__ import annotations

import argparse
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

MODULE = "Gravures Custom"

# ---------------------------------------------------------------------------
# DocType definitions
# ---------------------------------------------------------------------------

FORGE_ACTION = {
    "doctype": "DocType",
    "name": "Forge Action",
    "module": MODULE,
    "custom": 1,
    "istable": 1,
    "editable_grid": 1,
    "engine": "InnoDB",
    "field_order": ["code", "label", "engine_workflow", "output_suffix",
                    "result_state", "active"],
    "fields": [
        {"fieldname": "code", "fieldtype": "Data", "label": "Code",
         "reqd": 1, "in_list_view": 1, "columns": 2,
         "description": "Lowercase action folder name (letters, digits, dash, "
                        "underscore). Matches <inbox>/<code> and <outbox>/<code>."},
        {"fieldname": "label", "fieldtype": "Data", "label": "Label",
         "reqd": 1, "in_list_view": 1, "columns": 3,
         "description": "Operator-facing action name."},
        {"fieldname": "engine_workflow", "fieldtype": "Data", "label": "Engine workflow",
         "in_list_view": 1, "columns": 3,
         "description": "Workflow configured on the processing station for this action "
                        "(admin reference only; never shown as an engine name)."},
        {"fieldname": "output_suffix", "fieldtype": "Data", "label": "Output suffix",
         "in_list_view": 1, "columns": 2,
         "description": "Inserted before the source file extension, e.g. _prepared."},
        {"fieldname": "result_state", "fieldtype": "Select", "label": "Result state",
         "options": "\nConverted\nGenerated", "default": "Converted",
         "reqd": 1, "in_list_view": 1, "columns": 2},
        {"fieldname": "active", "fieldtype": "Check", "label": "Active",
         "default": "1", "in_list_view": 1, "columns": 1},
    ],
    "permissions": [],
    "sort_field": "modified",
    "sort_order": "ASC",
}

FORGE_PASS = {
    "doctype": "DocType",
    "name": "Forge Pass",
    "module": MODULE,
    "custom": 1,
    "istable": 0,
    "issingle": 0,
    "editable_grid": 1,
    "engine": "InnoDB",
    "autoname": "format:FP-{YYYY}-{#####}",
    "naming_rule": "Expression",
    "track_changes": 1,
    "title_field": "source_filename",
    "search_fields": "job,source_filename,action_code,status",
    "sort_field": "creation",
    "sort_order": "DESC",
    "field_order": [
        "sb_request", "job", "source_file", "source_filename", "action_code",
        "action_label", "col_break_request", "status", "requested_by",
        "requested_on", "sent_on", "finished_on", "attempts",
        "sb_source", "source_path", "source_sha256", "source_size",
        "sb_result", "output_file", "output_path", "output_row", "worker_id",
        "error", "log",
    ],
    "fields": [
        {"fieldname": "sb_request", "fieldtype": "Section Break", "label": "Request"},
        {"fieldname": "job", "fieldtype": "Link", "label": "Job",
         "options": "Gravure Job", "reqd": 1, "search_index": 1,
         "in_list_view": 1, "columns": 2},
        {"fieldname": "source_file", "fieldtype": "Data", "label": "Source file row",
         "reqd": 1,
         "description": "Row name in the job's Files table (Gravure File)."},
        {"fieldname": "source_filename", "fieldtype": "Data", "label": "Source file name",
         "in_list_view": 1, "columns": 2},
        {"fieldname": "action_code", "fieldtype": "Data", "label": "Action code",
         "reqd": 1, "in_list_view": 1, "columns": 2},
        {"fieldname": "action_label", "fieldtype": "Data", "label": "Action label",
         "in_list_view": 1, "columns": 2},
        {"fieldname": "col_break_request", "fieldtype": "Column Break", "label": ""},
        {"fieldname": "status", "fieldtype": "Select", "label": "Status",
         "options": "\nQueued\nSent\nWorking\nDone\nFailed\nTimed out\nCancelled",
         "default": "Queued", "reqd": 1, "in_list_view": 1, "columns": 2},
        {"fieldname": "requested_by", "fieldtype": "Link", "label": "Requested by",
         "options": "User", "read_only": 1},
        {"fieldname": "requested_on", "fieldtype": "Datetime", "label": "Requested on",
         "default": "now", "read_only": 1},
        {"fieldname": "sent_on", "fieldtype": "Datetime", "label": "Sent on",
         "read_only": 1},
        {"fieldname": "finished_on", "fieldtype": "Datetime", "label": "Finished on",
         "read_only": 1},
        {"fieldname": "attempts", "fieldtype": "Int", "label": "Attempts",
         "default": "0", "read_only": 1},
        {"fieldname": "sb_source", "fieldtype": "Section Break", "label": "Source snapshot",
         "collapsible": 1},
        {"fieldname": "source_path", "fieldtype": "Data", "label": "Source path",
         "length": 300, "read_only": 1},
        {"fieldname": "source_sha256", "fieldtype": "Data", "label": "Source SHA-256",
         "read_only": 1},
        {"fieldname": "source_size", "fieldtype": "Data", "label": "Source size",
         "read_only": 1},
        {"fieldname": "sb_result", "fieldtype": "Section Break", "label": "Result",
         "collapsible": 1},
        {"fieldname": "output_file", "fieldtype": "Data", "label": "Output file",
         "read_only": 1},
        {"fieldname": "output_path", "fieldtype": "Data", "label": "Output path",
         "length": 300, "read_only": 1},
        {"fieldname": "output_row", "fieldtype": "Data", "label": "Output row",
         "read_only": 1},
        {"fieldname": "worker_id", "fieldtype": "Data", "label": "Worker",
         "read_only": 1},
        {"fieldname": "error", "fieldtype": "Small Text", "label": "Error",
         "read_only": 1},
        {"fieldname": "log", "fieldtype": "Small Text", "label": "Log",
         "read_only": 1},
    ],
    "permissions": [
        {"role": "System Manager", "create": 1, "delete": 1, "email": 1, "export": 1,
         "print": 1, "read": 1, "report": 1, "share": 1, "write": 1},
        {"role": "Gravure Intake", "create": 1, "email": 1, "print": 1, "read": 1,
         "report": 1, "write": 1},
        {"role": "Gravure Prepress", "create": 1, "email": 1, "print": 1, "read": 1,
         "report": 1, "write": 1},
        {"role": "Gravure Imaging", "create": 1, "email": 1, "print": 1, "read": 1,
         "report": 1, "write": 1},
        {"role": "Gravure CS", "create": 1, "email": 1, "print": 1, "read": 1,
         "report": 1, "write": 1},
        {"role": "Gravure QC", "create": 1, "email": 1, "print": 1, "read": 1,
         "report": 1, "write": 1},
        {"role": "Gravure Engraving", "create": 1, "email": 1, "print": 1, "read": 1,
         "report": 1, "write": 1},
        {"role": "Gravure Worker", "create": 1, "read": 1, "write": 1},
        {"role": "Gravure Viewer", "read": 1, "report": 1},
    ],
    "links": [],
}

# ---------------------------------------------------------------------------
# Gravure Settings -> Forge block
# ---------------------------------------------------------------------------

FORGE_BLOCK = [
    {"fieldname": "sb_forge", "fieldtype": "Section Break", "label": "Forge"},
    {"fieldname": "forge_enabled", "fieldtype": "Check", "label": "Forge enabled",
     "default": "0"},
    {"fieldname": "forge_station", "fieldtype": "Data", "label": "Station label",
     "default": "Forge",
     "description": "Display name used for the processing station in ERP and audit rows."},
    {"fieldname": "col_break_forge", "fieldtype": "Column Break", "label": ""},
    {"fieldname": "forge_inbox", "fieldtype": "Data", "label": "Staging inbox folder",
     "description": "Absolute NAS path outside the job root. The station picks up "
                    "<inbox>/<action code>/<pass>__<file>."},
    {"fieldname": "forge_outbox", "fieldtype": "Data", "label": "Staging outbox folder",
     "description": "Absolute NAS path outside the job root. The station writes "
                    "<outbox>/<action code>/<pass>__* and <pass>.done or <pass>.error."},
    {"fieldname": "forge_poll_seconds", "fieldtype": "Int",
     "label": "Poll interval (seconds)", "default": "5"},
    {"fieldname": "forge_timeout_minutes", "fieldtype": "Int",
     "label": "Pass timeout (minutes)", "default": "20"},
    {"fieldname": "forge_stable_seconds", "fieldtype": "Int",
     "label": "Output settle time (seconds)", "default": "10",
     "description": "Wait this long after the last outbox change before accepting an "
                    "output that has no .done marker."},
    {"fieldname": "forge_max_parallel", "fieldtype": "Int",
     "label": "Max parallel passes", "default": "1"},
    {"fieldname": "sb_forge_actions", "fieldtype": "Section Break",
     "label": "Forge actions"},
    {"fieldname": "forge_actions", "fieldtype": "Table", "label": "Actions",
     "options": "Forge Action",
     "description": "Action codes map to folders on the processing station. Keep "
                    "engine details in the admin rows, never in labels."},
    {"fieldname": "sb_forge_status", "fieldtype": "Section Break",
     "label": "Forge status", "collapsible": 1},
    {"fieldname": "forge_worker_version", "fieldtype": "Data",
     "label": "Forge worker version", "read_only": 1},
    {"fieldname": "forge_worker_host", "fieldtype": "Data",
     "label": "Forge worker host", "read_only": 1},
    {"fieldname": "forge_worker_last_seen", "fieldtype": "Datetime",
     "label": "Forge worker last seen", "read_only": 1},
    {"fieldname": "forge_worker_error", "fieldtype": "Small Text",
     "label": "Forge worker last error", "read_only": 1},
]

FORGE_BLOCK_NAMES = [f["fieldname"] for f in FORGE_BLOCK]
FORGE_BLOCK_SET = set(FORGE_BLOCK_NAMES)
OLD_AE_BREAKS = {"sb_ae", "col_break_sb_ae"}

# Roles that can open a Gravure Job form but currently have no read permission
# on Gravure Settings. The Files-tab client script reads Gravure Settings to
# render the tables, the Open folder button and Forge controls; grant only the
# read permission needed for that (additive, never removes existing grants).
SETTINGS_READ_ROLES = ("Gravure Imaging", "Gravure Viewer")


def is_old_ae_field(fieldname: str) -> bool:
    return fieldname.startswith("ae_") or fieldname in OLD_AE_BREAKS


def _is_blank(value) -> bool:
    if value is None:
        return True
    if isinstance(value, bool):
        return not value
    return str(value).strip() in ("", "0", "No", "false", "False", "None")


def plan_settings_fields(existing_fields: list, settings_values: dict) -> dict:
    """Return the planned Gravure Settings field list, or raise ValueError.

    - refuses to remove old AE placeholders if any holds a value
    - removes the old AE placeholder block (no AE/Esko labels remain)
    - adds/updates the Forge block in canonical order, before Navigator if present
    """
    existing_fields = [dict(f) for f in (existing_fields or [])]
    settings_values = settings_values or {}

    filled = []
    for f in existing_fields:
        fn = f.get("fieldname") or ""
        if is_old_ae_field(fn) and fn.startswith("ae_"):
            if not _is_blank(settings_values.get(fn)):
                filled.append((fn, settings_values.get(fn)))
    if filled:
        detail = ", ".join(f"{k}={v!r}" for k, v in filled)
        raise ValueError(
            "old AE placeholder fields still hold values; refusing to remove them "
            f"({detail}). Clear or migrate those values first.")

    by_name = {f.get("fieldname"): f for f in existing_fields}
    removed = [f["fieldname"] for f in existing_fields if is_old_ae_field(f.get("fieldname") or "")]

    kept = [dict(f) for f in existing_fields
            if not is_old_ae_field(f.get("fieldname") or "")
            and (f.get("fieldname") or "") not in FORGE_BLOCK_SET]

    block = []
    added = []
    for canon in FORGE_BLOCK:
        name = canon["fieldname"]
        if name in by_name:
            block.append(dict(by_name[name]))
        else:
            block.append(dict(canon))
            added.append(name)

    names = [f.get("fieldname") for f in kept]
    pos = names.index("sb_nav") if "sb_nav" in names else len(kept)
    fields = kept[:pos] + block + kept[pos:]
    for idx, f in enumerate(fields, start=1):
        f["idx"] = idx

    return {
        "fields": fields,
        "field_order": [f["fieldname"] for f in fields],
        "added": added,
        "removed": removed,
        "moved": [n for n in FORGE_BLOCK_NAMES if n not in added],
    }


def _readonly_permission(role: str) -> dict:
    return {
        "role": role,
        "permlevel": 0,
        "read": 1,
        "write": 0,
        "create": 0,
        "delete": 0,
        "submit": 0,
        "cancel": 0,
        "amend": 0,
        "report": 0,
        "export": 0,
        "share": 0,
        "print": 1,
        "email": 1,
        "import": 0,
        "if_owner": 0,
        "select": 0,
        "mask": 0,
        "impersonate": 0,
    }


def plan_settings_permissions(existing_permissions: list) -> dict:
    """Add read-only Gravure Settings access for job roles that lack it.

    Existing permission rows are preserved exactly as returned. Missing roles
    get a new read-only row; re-running returns no additions.
    """
    perms = [dict(p) for p in (existing_permissions or [])]
    have = {p.get("role") for p in perms}
    added = []
    for role in SETTINGS_READ_ROLES:
        if role in have:
            continue
        added.append(role)
        perms.append(_readonly_permission(role))
    return {"permissions": perms, "added": added}


# ---------------------------------------------------------------------------
# Live operations
# ---------------------------------------------------------------------------

def ensure_doctype(payload):
    name = payload["name"]
    try:
        fr.get_doc("DocType", name)
        print(f"  [SKIP]   {name}: DocType exists")
        return False
    except fr.FrappeError as exc:
        if exc.status != 404:
            raise
    print(f"  [CREATE] {name}: DocType, {len(payload.get('fields', []))} fields, "
          f"autoname={payload.get('autoname') or '-'}")
    fr.insert(payload)
    print(f"  [OK]     {name}: created")
    return True


def apply_settings_plan(plan: dict) -> None:
    fr.update("DocType", "Gravure Settings", {
        "fields": plan["fields"],
        "field_order": plan["field_order"],
    })


def main() -> int:
    ap = argparse.ArgumentParser(description="Create the Forge connection schema in ERPNext")
    ap.add_argument("--apply", action="store_true", help="write to the site (default: dry run)")
    args = ap.parse_args()

    print(f"site: {fr.SITE}")
    print(f"user: {fr.ping()}")
    print(f"mode: {'APPLY' if args.apply else 'DRY RUN — nothing will be written'}\n")

    print("1. Gravure Settings -> Forge")
    meta = fr.get("/api/resource/DocType/Gravure%20Settings")
    settings_doc = fr.get("/api/resource/" + urllib.parse.quote("Gravure Settings")
                          + "/" + urllib.parse.quote("Gravure Settings"))
    try:
        plan = plan_settings_fields(meta.get("fields") or [], settings_doc or {})
    except ValueError as exc:
        print(f"  [STOP]   {exc}")
        return 1
    perm_plan = plan_settings_permissions(meta.get("permissions") or [])
    print(f"  remove old placeholders : {plan['removed'] or '(none)'}")
    print(f"  add Forge fields        : {plan['added'] or '(none)'}")
    print(f"  keep/reorder Forge      : {len(plan['moved'])} field(s)")
    print(f"  add Settings read roles : {perm_plan['added'] or '(none)'}")
    print(f"  resulting field count   : {len(plan['fields'])}")

    print("\n2. Forge Action (child DocType)")
    try:
        fr.get_doc("DocType", "Forge Action")
        print("  [SKIP]   Forge Action: DocType exists")
    except fr.FrappeError as exc:
        if exc.status != 404:
            raise
        print(f"  [CREATE] Forge Action: {len(FORGE_ACTION['fields'])} fields")

    print("\n3. Forge Pass (DocType)")
    try:
        fr.get_doc("DocType", "Forge Pass")
        print("  [SKIP]   Forge Pass: DocType exists")
    except fr.FrappeError as exc:
        if exc.status != 404:
            raise
        print(f"  [CREATE] Forge Pass: {len(FORGE_PASS['fields'])} fields, "
              f"autoname={FORGE_PASS['autoname']}, "
              f"{len(FORGE_PASS['permissions'])} role permissions")

    if not args.apply:
        print("\nDry run — nothing written. Re-run with --apply.")
        return 0

    print("\nApplying...")
    ensure_doctype(FORGE_ACTION)
    ensure_doctype(FORGE_PASS)
    apply_settings_plan(plan)
    if perm_plan["added"]:
        fr.update("DocType", "Gravure Settings", {"permissions": perm_plan["permissions"]})

    # Verify by reading back.
    check_meta = fr.get("/api/resource/DocType/Gravure%20Settings")
    got = [f["fieldname"] for f in check_meta.get("fields", [])]
    print(f"\nVerify Gravure Settings: {len(got)} fields")
    print("  " + ", ".join(got))
    missing = [f for f in FORGE_BLOCK_NAMES if f not in got]
    leftover = [n for n in got if is_old_ae_field(n)]
    got_roles = {p.get("role") for p in (check_meta.get("permissions") or [])}
    missing_roles = [r for r in SETTINGS_READ_ROLES if r not in got_roles]
    if missing or leftover or missing_roles:
        print(f"  [WARN] missing={missing} leftover={leftover} "
              f"missing_read_roles={missing_roles}")
        return 1
    print(f"Verify Gravure Settings read roles: {sorted(got_roles)}")
    for dt in ("Forge Action", "Forge Pass"):
        got_dt = fr.get_doc("DocType", dt)
        print(f"Verify {dt}: {len(got_dt.get('fields', []))} fields")
    print("\nForge schema applied. Review it in ERPNext before enabling Forge.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
