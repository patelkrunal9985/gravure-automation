"""Create the Gravure Automation objects on the live site.

ADDITIVE ONLY. Creates new DocTypes, Roles, a Single and a Workflow.
Modifies no existing DocType, Custom Field, Property Setter or Workflow.

Idempotent: anything that already exists is reported and skipped, never updated.

Usage:
    python scripts/build_erp_objects.py --dry-run
    python scripts/build_erp_objects.py --apply
"""

import argparse
import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

MODULE = "Gravures Custom"
APPLY = False


def log(kind, name, detail=""):
    print(f"  [{kind:6}] {name}{('  ' + detail) if detail else ''}")


def ensure_role(role_name, description, desk=1):
    if fr.exists("Role", role_name):
        log("SKIP", role_name, "role exists")
        return False
    if not APPLY:
        log("CREATE", role_name, "role")
        return True
    fr.insert({
        "doctype": "Role",
        "role_name": role_name,
        "desk_access": desk,
        "description": description,
    })
    log("OK", role_name, "role created")
    return True


def ensure_doctype(payload):
    name = payload["name"]
    try:
        existing = fr.get(f"/api/resource/DocType/{urllib.parse.quote(name, safe='')}")
        log("SKIP", name, f"doctype exists (modified {str(existing.get('modified'))[:19]})")
        return False
    except fr.FrappeError as exc:
        if exc.status != 404:
            raise

    if not APPLY:
        fcount = len(payload.get("fields", []))
        log("CREATE", name, f"doctype, {fcount} fields, autoname={payload.get('autoname') or '-'}")
        return True

    fr.insert(payload)
    log("OK", name, "doctype created")
    return True


# --------------------------------------------------------------------------
# field builders
# --------------------------------------------------------------------------

def sec(fieldname, label, collapsible=0):
    f = {"fieldname": fieldname, "fieldtype": "Section Break", "label": label}
    if collapsible:
        f["collapsible"] = 1
    return f


def fetch(fieldname, label, fieldtype, from_field, read_only=1, **kw):
    f = {
        "fieldname": fieldname,
        "fieldtype": fieldtype,
        "label": label,
        "fetch_from": from_field,
        "read_only": read_only,
    }
    if fieldtype == "Check":
        f["default"] = "0"
    f.update(kw)
    return f


# --------------------------------------------------------------------------
# children
# --------------------------------------------------------------------------

GRAVURE_PARAM = {
    "doctype": "DocType",
    "name": "Gravure Param",
    "module": MODULE,
    "custom": 1,
    "istable": 1,
    "editable_grid": 1,
    "engine": "InnoDB",
    "field_order": ["parameter", "erp_field", "value", "source", "rule_id"],
    "fields": [
        {"fieldname": "parameter", "fieldtype": "Data", "label": "Parameter",
         "reqd": 1, "in_list_view": 1, "columns": 3,
         "description": "Name of the value, e.g. cylinder_diameter"},
        {"fieldname": "erp_field", "fieldtype": "Data", "label": "ERP field",
         "in_list_view": 1, "columns": 3,
         "description": "The Sales Order field the value was read from, when source is SOURCE"},
        {"fieldname": "value", "fieldtype": "Data", "label": "Value", "in_list_view": 1, "columns": 2},
        {"fieldname": "source", "fieldtype": "Select", "label": "Source",
         "options": "\nSOURCE\nDERIVED\nUNKNOWN", "default": "UNKNOWN",
         "reqd": 1, "in_list_view": 1, "columns": 2,
         "description": "SOURCE = copied from an ERP field. DERIVED = computed by a rule (rule id required). UNKNOWN = no verified source, blocks the job."},
        {"fieldname": "rule_id", "fieldtype": "Data", "label": "Rule ID", "columns": 2,
         "description": "Required when Source is DERIVED"},
    ],
    "permissions": [],
    "sort_field": "modified",
    "sort_order": "ASC",
}

GRAVURE_FILE = {
    "doctype": "DocType",
    "name": "Gravure File",
    "module": MODULE,
    "custom": 1,
    "istable": 1,
    "editable_grid": 1,
    "engine": "InnoDB",
    "field_order": ["filename", "role", "state", "size", "sha256", "full_path", "version"],
    "fields": [
        {"fieldname": "filename", "fieldtype": "Data", "label": "File name",
         "reqd": 1, "in_list_view": 1, "columns": 4},
        {"fieldname": "role", "fieldtype": "Select", "label": "Role",
         "options": "\nCustomer\nKreativ\nArtpro Approved\nXML\nNavigator",
         "in_list_view": 1, "columns": 2},
        {"fieldname": "state", "fieldtype": "Select", "label": "State",
         "options": "\nPending\nReceived\nConverted\nGenerated\nManual\nSuperseded\nMissing\nFailed",
         "in_list_view": 1, "columns": 2},
        {"fieldname": "size", "fieldtype": "Data", "label": "Size"},
        {"fieldname": "sha256", "fieldtype": "Data", "label": "SHA-256",
         "description": "Mandatory in practice: it is the only proof of which exact file went to the customer."},
        {"fieldname": "full_path", "fieldtype": "Data", "label": "Full path"},
        {"fieldname": "version", "fieldtype": "Int", "label": "Version", "default": "1"},
    ],
    "permissions": [],
    "sort_field": "modified",
    "sort_order": "ASC",
}

GRAVURE_STAGE = {
    "doctype": "DocType",
    "name": "Gravure Stage",
    "module": MODULE,
    "custom": 1,
    "istable": 1,
    "editable_grid": 1,
    "engine": "InnoDB",
    "field_order": ["stage", "mode", "owner_role", "tool", "tool_version",
                    "state", "started", "finished", "log"],
    "fields": [
        {"fieldname": "stage", "fieldtype": "Data", "label": "Stage",
         "reqd": 1, "in_list_view": 1, "columns": 3},
        {"fieldname": "mode", "fieldtype": "Select", "label": "Mode",
         "options": "AUTO\nMANUAL", "default": "AUTO", "in_list_view": 1, "columns": 1},
        {"fieldname": "owner_role", "fieldtype": "Data", "label": "Owner role", "columns": 2},
        {"fieldname": "tool", "fieldtype": "Data", "label": "Tool", "in_list_view": 1, "columns": 2},
        {"fieldname": "tool_version", "fieldtype": "Data", "label": "Tool version"},
        {"fieldname": "state", "fieldtype": "Select", "label": "State",
         "options": "\nPENDING\nRUNNING\nDONE\nBLOCKED\nFAILED\nSKIPPED",
         "default": "PENDING", "in_list_view": 1, "columns": 1},
        {"fieldname": "started", "fieldtype": "Datetime", "label": "Started"},
        {"fieldname": "finished", "fieldtype": "Datetime", "label": "Finished"},
        {"fieldname": "log", "fieldtype": "Small Text", "label": "Log"},
    ],
    "permissions": [],
    "sort_field": "modified",
    "sort_order": "ASC",
}

# --------------------------------------------------------------------------
# parent
# --------------------------------------------------------------------------

GRAVURE_JOB_FIELDS = [
    sec("sb_so", "Sales order"),
    {"fieldname": "so_number", "fieldtype": "Data", "label": "Sales Order No",
     "reqd": 1, "unique": 1, "in_list_view": 1, "columns": 3,
     "description": "Document name. Typing the Sales Order number is the search."},
    {"fieldname": "sales_order", "fieldtype": "Link", "label": "Sales Order",
     "options": "Sales Order", "reqd": 1, "search_index": 1},
    fetch("customer", "Customer", "Data", "sales_order.customer_name", in_list_view=1, columns=3),
    fetch("job_name", "Job name", "Data", "sales_order.custom_job_name", in_list_view=1, columns=3),
    fetch("job_type", "Job type", "Data", "sales_order.custom_jobtype"),
    fetch("no_of_cylinders", "No of cylinders", "Int", "sales_order.custom_no_of_cylinders"),
    fetch("delivery_date", "Delivery date", "Date", "sales_order.delivery_date"),
    fetch("urgency", "Urgency", "Data", "sales_order.custom_urgency"),

    sec("sb_cyl", "Cylinder and layout"),
    fetch("cylinder_diameter", "Cylinder diameter (mm)", "Float", "sales_order.custom_cylinder_diameter"),
    fetch("design_width", "Design width (mm)", "Float", "sales_order.custom_design_width"),
    fetch("design_height", "Design height (mm)", "Float", "sales_order.custom_design_hight"),
    fetch("full_width", "Full width (mm)", "Float", "sales_order.custom_full_width"),
    fetch("material_width", "Material width (mm)", "Float", "sales_order.custom_material_width"),
    fetch("repeats", "Repeats", "Float", "sales_order.custom_repeats"),
    fetch("steps", "Steps", "Float", "sales_order.custom_steps"),
    fetch("pie_value", "Pie value", "Float", "sales_order.custom_pie_value"),
    fetch("degree", "Degree", "Float", "sales_order.custom_degree"),

    sec("sb_pol", "Prepress policy"),
    fetch("printing_side", "Printing side", "Data", "sales_order.custom_printing_side"),
    fetch("print_on", "Print on", "Data", "sales_order.custom_print_on"),
    fetch("ink_type", "Ink type", "Data", "sales_order.custom_ink_type"),
    fetch("web_direction", "Web direction", "Data", "sales_order.custom_web_direction"),
    fetch("eye_mark", "Eye mark", "Check", "sales_order.custom_eye_mark"),
    fetch("tracker_line", "Tracker line", "Check", "sales_order.custom_tracker_line"),
    fetch("slitting_mark", "Slitting mark", "Check", "sales_order.custom_slitting_mark"),
    fetch("sr_mark", "SR mark", "Check", "sales_order.custom_sr_mark"),
    fetch("artwork_approved", "Artwork approved", "Date", "sales_order.custom_artwork_approved"),
    fetch("artwork_received_as", "Artwork received as", "Data", "sales_order.custom_artwork_received_as"),

    sec("sb_auto", "Automation"),
    {"fieldname": "job_folder", "fieldtype": "Data", "label": "Job folder path",
     "read_only": 1,
     "description": "Absolute NAS path, written by the worker. Never typed by hand."},
    {"fieldname": "ae_ticket", "fieldtype": "Data", "label": "AE ticket",
     "description": "Blank until the plant confirms which ticket to use."},
    {"fieldname": "ae_job_id", "fieldtype": "Data", "label": "AE job id", "read_only": 1},
    {"fieldname": "last_worker_poll", "fieldtype": "Datetime", "label": "Last worker poll",
     "read_only": 1},

    sec("sb_prov", "Provenance", collapsible=1),
    {"fieldname": "provenance", "fieldtype": "Table", "label": "Parameters",
     "options": "Gravure Param",
     "description": "One row per parameter. No verified source blocks the job."},

    sec("sb_files", "Files", collapsible=1),
    {"fieldname": "files", "fieldtype": "Table", "label": "Files", "options": "Gravure File"},

    sec("sb_stages", "Stages", collapsible=1),
    {"fieldname": "stages", "fieldtype": "Table", "label": "Stages", "options": "Gravure Stage"},
]

GRAVURE_ROLES = [
    "Gravure Intake", "Gravure Prepress", "Gravure Imaging", "Gravure QC",
    "Gravure CS", "Gravure Engraving", "Gravure Worker", "Gravure Viewer",
]

GRAVURE_JOB = {
    "doctype": "DocType",
    "name": "Gravure Job",
    "module": MODULE,
    "custom": 1,
    "istable": 0,
    "issingle": 0,
    "editable_grid": 1,
    "engine": "InnoDB",
    "autoname": "field:so_number",
    "naming_rule": "By fieldname",
    "track_changes": 1,
    "title_field": "so_number",
    "search_fields": "so_number,customer,job_name",
    "show_title_field_in_link": 1,
    "sort_field": "modified",
    "sort_order": "DESC",
    "field_order": [f["fieldname"] for f in GRAVURE_JOB_FIELDS],
    "fields": GRAVURE_JOB_FIELDS,
    "permissions": [
        {"role": "System Manager", "create": 1, "delete": 1, "email": 1, "export": 1,
         "print": 1, "read": 1, "report": 1, "share": 1, "write": 1},
        {"role": "Gravure Intake", "create": 1, "email": 1, "print": 1, "read": 1,
         "report": 1, "write": 1},
        {"role": "Gravure Prepress", "email": 1, "print": 1, "read": 1, "report": 1, "write": 1},
        {"role": "Gravure Imaging", "email": 1, "print": 1, "read": 1, "report": 1, "write": 1},
        {"role": "Gravure QC", "email": 1, "print": 1, "read": 1, "report": 1, "write": 1},
        {"role": "Gravure CS", "email": 1, "print": 1, "read": 1, "report": 1, "write": 1},
        {"role": "Gravure Engraving", "email": 1, "print": 1, "read": 1, "report": 1},
        {"role": "Gravure Worker", "read": 1, "write": 1},
        {"role": "Gravure Viewer", "read": 1, "report": 1},
    ],
    "links": [],
}

GRAVURE_SETTINGS = {
    "doctype": "DocType",
    "name": "Gravure Settings",
    "module": MODULE,
    "custom": 1,
    "istable": 0,
    "issingle": 1,
    "engine": "InnoDB",
    "field_order": ["sb_nas", "nas_root", "allowed_root_name",
                    "sb_ae", "ae_hotfolder", "ae_ticket", "ae_result_folder",
                    "sb_nav", "navigator_hotfolder",
                    "sb_worker", "worker_poll_seconds",
                    "sb_rules", "rules_verified"],
    "fields": [
        sec("sb_nas", "NAS"),
        {"fieldname": "nas_root", "fieldtype": "Data", "label": "NAS root",
         "default": "/share/KGAUTOMATION", "reqd": 1},
        {"fieldname": "allowed_root_name", "fieldtype": "Data", "label": "Allowed root name",
         "default": "KGAUTOMATION", "reqd": 1,
         "description": "The worker refuses any path whose root folder is not named this."},
        sec("sb_ae", "Esko Automation Engine"),
        {"fieldname": "ae_hotfolder", "fieldtype": "Data", "label": "AE hot folder",
         "description": "Blank until confirmed. Not guessed."},
        {"fieldname": "ae_ticket", "fieldtype": "Data", "label": "AE ticket name",
         "description": "Blank until the plant confirms which ticket to use."},
        {"fieldname": "ae_result_folder", "fieldtype": "Data", "label": "AE result folder"},
        sec("sb_nav", "Navigator"),
        {"fieldname": "navigator_hotfolder", "fieldtype": "Data", "label": "Navigator hot folder",
         "description": "Blank until the submission mechanism is confirmed."},
        sec("sb_worker", "Worker"),
        {"fieldname": "worker_poll_seconds", "fieldtype": "Int", "label": "Poll interval (seconds)",
         "default": "15"},
        sec("sb_rules", "Shop rules"),
        {"fieldname": "rules_verified", "fieldtype": "Check",
         "label": "Shop rules verified by the plant",
         "description": "Until ticked, no rule is trusted and derived values must not be applied."},
    ],
    "permissions": [
        {"role": "System Manager", "create": 1, "delete": 1, "email": 1, "print": 1,
         "read": 1, "share": 1, "write": 1},
        {"role": "Gravure Intake", "read": 1},
        {"role": "Gravure Prepress", "read": 1},
        {"role": "Gravure QC", "read": 1},
        {"role": "Gravure CS", "read": 1},
        {"role": "Gravure Engraving", "read": 1},
        {"role": "Gravure Worker", "read": 1},
    ],
    "links": [],
}

# --------------------------------------------------------------------------
# workflow
# --------------------------------------------------------------------------

WF_STATES = [
    ("Draft", 0, "Gravure Intake"),
    ("Folders Created", 0, "Gravure Worker"),
    ("Files Received", 0, "Gravure Intake"),
    ("Converted", 0, "Gravure Prepress"),
    ("Prepress", 0, "Gravure Prepress"),
    ("Internal QC", 0, "Gravure QC"),
    ("Awaiting Customer", 0, "Gravure CS"),
    ("Approved", 0, "Gravure CS"),
    ("Imposed", 0, "Gravure Prepress"),
    ("Ready to Engrave", 0, "Gravure Prepress"),
    ("Delivered", 1, "Gravure CS"),
    ("Hold", 0, "Gravure CS"),
]

WF_TRANSITIONS = [
    ("Draft", "Create Folders", "Folders Created", "Gravure Intake"),
    ("Folders Created", "Receive Artwork", "Files Received", "Gravure Intake"),
    ("Files Received", "Convert to PDF", "Converted", "Gravure Prepress"),
    ("Converted", "Run Prepress", "Prepress", "Gravure Prepress"),
    ("Prepress", "Send to Internal QC", "Internal QC", "Gravure Prepress"),
    ("Internal QC", "Pass QC", "Awaiting Customer", "Gravure QC"),
    ("Internal QC", "Fail QC", "Prepress", "Gravure QC"),
    ("Awaiting Customer", "Customer Approved", "Approved", "Gravure CS"),
    ("Awaiting Customer", "Customer Change Request", "Prepress", "Gravure CS"),
    ("Approved", "Impose", "Imposed", "Gravure Prepress"),
    ("Imposed", "Submit to Navigator", "Ready to Engrave", "Gravure Prepress"),
    ("Ready to Engrave", "Mark Delivered", "Delivered", "Gravure CS"),
    ("Files Received", "Put on Hold", "Hold", "Gravure CS"),
    ("Prepress", "Put on Hold", "Hold", "Gravure CS"),
    ("Awaiting Customer", "Put on Hold", "Hold", "Gravure CS"),
    ("Hold", "Resume Prepress", "Prepress", "Gravure Prepress"),
]

WORKFLOW = {
    "doctype": "Workflow",
    "workflow_name": "Gravure Prepress",
    "document_type": "Gravure Job",
    "workflow_state_field": "workflow_state",
    "is_active": 1,
    "send_email_alert": 0,
    "states": [
        {"state": s, "doc_status": ds, "allow_edit": role}
        for s, ds, role in WF_STATES
    ],
    "transitions": [
        {"state": a, "action": act, "next_state": b, "allowed": role,
         "allow_self_approval": 1}
        for a, act, b, role in WF_TRANSITIONS
    ],
}


def ensure_workflow(payload):
    name = payload["workflow_name"]
    if fr.exists("Workflow", name):
        log("SKIP", name, "workflow exists")
        return False
    if not APPLY:
        log("CREATE", name,
            f"workflow on {payload['document_type']}: "
            f"{len(payload['states'])} states, {len(payload['transitions'])} transitions")
        return True
    fr.insert(payload)
    log("OK", name, "workflow created")
    return True


def main():
    global APPLY

    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--dry-run", action="store_true")
    g.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    APPLY = args.apply

    print(f"site: {fr.SITE}")
    print(f"user: {fr.ping()}")
    print(f"mode: {'APPLY' if APPLY else 'DRY RUN — nothing will be written'}\n")

    print("1. Roles")
    for r in GRAVURE_ROLES:
        ensure_role(r, f"Gravure automation: {r.split(' ', 1)[1].lower()}")

    print("\n2. Child DocTypes")
    ensure_doctype(GRAVURE_PARAM)
    ensure_doctype(GRAVURE_FILE)
    ensure_doctype(GRAVURE_STAGE)

    print("\n3. Main DocType")
    ensure_doctype(GRAVURE_JOB)

    print("\n4. Settings Single")
    ensure_doctype(GRAVURE_SETTINGS)

    print("\n5. Workflow")
    ensure_workflow(WORKFLOW)

    print("\nNothing existing was modified." if APPLY else "\nDry run complete.")


if __name__ == "__main__":
    main()
