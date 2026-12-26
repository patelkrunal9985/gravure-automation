"""Export the live Gravure/Forge ERP setup into the gravure_automation app.

Reads from the live ERP (via scripts/frappe_rest.py) and writes:

  frappe_app/gravure_automation/gravure_automation/gravure_automation/doctype/
      7 standard DocType JSON files (module = Gravure Automation)

  frappe_app/gravure_automation/gravure_automation/data/setup.json
      roles, workflow states/actions/workflow, Gravure Settings values
      (including Forge Actions) and the list of Client Script files

  frappe_app/gravure_automation/gravure_automation/client_scripts/*.js
      the three Client Scripts currently deployed on the live site

The live records are custom DocTypes/objects in module "Gravures Custom".
In the app they become standard objects owned by the app's module
"Gravure Automation".

Business records (Gravure Job, Forge Pass) are deliberately NOT exported.
Runtime heartbeat values (worker_last_seen, worker_last_error) are also not
seeded so a new site never claims a worker has already connected.

Use --check to verify the repo is in sync with live without writing anything.

Usage:
    python scripts/sync_live_doctypes_to_app.py
    python scripts/sync_live_doctypes_to_app.py --check
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
APP_ROOT = ROOT / "frappe_app" / "gravure_automation"
APP_PACKAGE = APP_ROOT / "gravure_automation"
APP_MODULE = "Gravure Automation"
DOCTYPE_DIR = APP_PACKAGE / "gravure_automation" / "doctype"
DATA_FILE = APP_PACKAGE / "data" / "setup.json"
CLIENT_SCRIPT_DIR = APP_PACKAGE / "client_scripts"

DOCTYPES = {
    "Gravure Job": "gravure_job",
    "Gravure File": "gravure_file",
    "Gravure Param": "gravure_param",
    "Gravure Stage": "gravure_stage",
    "Gravure Settings": "gravure_settings",
    "Forge Pass": "forge_pass",
    "Forge Action": "forge_action",
}

FIELD_META_KEYS = {
    "name", "owner", "creation", "modified", "modified_by", "docstatus", "idx",
    "parent", "parentfield", "parenttype", "doctype",
}

FIELD_KEY_ORDER = [
    "fieldname", "fieldtype", "label", "options", "reqd", "unique", "read_only",
    "hidden", "default", "fetch_from", "fetch_if_empty", "in_list_view",
    "in_standard_filter", "in_global_search", "in_preview", "columns",
    "description", "allow_on_submit", "no_copy", "set_only_once", "collapsible",
    "permlevel", "search_index", "length", "precision", "align", "depends_on",
    "mandatory_depends_on", "read_only_depends_on", "hide_border", "print_hide",
    "print_hide_if_no_value", "report_hide", "in_import_template", "sticky",
    "button_color", "mask", "is_virtual", "not_nullable", "show_on_timeline",
    "make_attachment_public", "ignore_xss_filter", "remember_last_selected_value",
    "allow_in_quick_entry", "allow_bulk_edit", "translatable", "bold", "in_filter",
    "show_description_on_click",
]

# Live keeps the workflow state field as a separate hidden Custom Field. The app
# owns the DocType, so the field belongs in gravure_job.json.
WORKFLOW_STATE_FIELD = {
    "fieldname": "workflow_state",
    "fieldtype": "Link",
    "label": "Workflow State",
    "options": "Workflow State",
    "hidden": 1,
    "no_copy": 1,
    "allow_on_submit": 1,
}

TOP_KEYS = [
    "istable", "issingle", "is_submittable", "editable_grid", "engine",
    "autoname", "naming_rule", "allow_rename", "title_field", "search_fields",
    "show_title_field_in_link", "track_changes", "allow_bulk_edit", "quick_entry",
    "sort_field", "sort_order", "actions", "links", "states",
]

# Heartbeat / last error are runtime status written by the worker, not config.
# They stay empty on a fresh site until a worker actually connects.
RUNTIME_SETTINGS_FIELDS = {"worker_last_seen", "worker_last_error"}


def clean_field(raw: dict) -> dict:
    vals = {}
    for k, v in raw.items():
        if k in FIELD_META_KEYS:
            continue
        if v in (None, "", 0, False, [], {}):
            continue
        vals[k] = v

    ordered = {}
    for k in FIELD_KEY_ORDER:
        if k in vals:
            ordered[k] = vals.pop(k)
    for k in sorted(vals):
        ordered[k] = vals[k]
    return ordered


def clean_permission(raw: dict) -> dict:
    vals = {}
    for k, v in raw.items():
        if k in FIELD_META_KEYS:
            continue
        if v in (None, "", 0, False, [], {}):
            continue
        vals[k] = v
    ordered = {}
    if "role" in vals:
        ordered["role"] = vals.pop("role")
    for k in sorted(vals):
        ordered[k] = vals[k]
    return ordered


def quote(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def fetch_doctype(name: str) -> dict:
    return fr.get("/api/resource/DocType/" + quote(name))


def app_doctype_payload(name: str, live: dict | None = None) -> dict:
    live = live or fetch_doctype(name)
    raw_fields = sorted(live.get("fields") or [], key=lambda f: f.get("idx") or 0)
    fields = [clean_field(f) for f in raw_fields]

    if name == "Gravure Job" and not any(f.get("fieldname") == "workflow_state" for f in fields):
        fields.append(dict(WORKFLOW_STATE_FIELD))

    payload = {
        "doctype": "DocType",
        "name": name,
        "module": APP_MODULE,
        "custom": 0,
    }
    for key in TOP_KEYS:
        if key in ("istable", "issingle", "is_submittable", "editable_grid"):
            payload[key] = int(live.get(key) or 0)
        elif key == "engine":
            payload[key] = live.get(key) or "InnoDB"
        elif key in ("actions", "links", "states"):
            payload[key] = live.get(key) or []
        elif key in live and live.get(key) not in (None, ""):
            payload[key] = live.get(key)

    if live.get("creation"):
        payload["creation"] = live.get("creation")
    if live.get("modified"):
        payload["modified"] = live.get("modified")

    payload["field_order"] = [f["fieldname"] for f in fields]
    payload["fields"] = fields
    payload["permissions"] = [
        clean_permission(p) for p in (live.get("permissions") or [])
    ]
    return payload


def build_workflow_setup() -> tuple[list, list, dict]:
    wf = fr.get("/api/resource/Workflow/" + quote("Gravure Prepress"))

    states = []
    for row in sorted(wf.get("states") or [], key=lambda r: r.get("idx") or 0):
        state = {
            "state": row.get("state"),
            "doc_status": str(row.get("doc_status") if row.get("doc_status") is not None else "0"),
            "allow_edit": row.get("allow_edit") or "",
            "send_email": int(row.get("send_email") or 0),
        }
        for extra in ("evaluate_as_expression", "is_optional_state", "avoid_status_override"):
            if row.get(extra):
                state[extra] = row.get(extra)
        states.append(state)

    transitions = []
    for row in sorted(wf.get("transitions") or [], key=lambda r: r.get("idx") or 0):
        transition = {
            "state": row.get("state"),
            "action": row.get("action"),
            "next_state": row.get("next_state"),
            "allowed": row.get("allowed") or "",
            "allow_self_approval": int(row.get("allow_self_approval") or 0),
            "send_email_to_creator": int(row.get("send_email_to_creator") or 0),
        }
        if row.get("condition"):
            transition["condition"] = row.get("condition")
        transitions.append(transition)

    workflow = {
        "name": wf.get("name") or wf.get("workflow_name"),
        "document_type": wf.get("document_type"),
        "workflow_state_field": wf.get("workflow_state_field") or "workflow_state",
        "is_active": int(wf.get("is_active") or 0),
        "override_status": int(wf.get("override_status") or 0),
        "send_email_alert": int(wf.get("send_email_alert") or 0),
        "enable_action_confirmation": int(wf.get("enable_action_confirmation") or 0),
        "states": states,
        "transitions": transitions,
    }

    state_names = sorted({r["state"] for r in states} |
                         {t["state"] for t in transitions} |
                         {t["next_state"] for t in transitions})
    workflow_states = []
    for state_name in state_names:
        live_state = fr.get("/api/resource/" + quote("Workflow State") + "/" + quote(state_name))
        entry = {"name": state_name, "style": live_state.get("style") or ""}
        workflow_states.append(entry)

    action_names = sorted({t["action"] for t in transitions if t.get("action")})
    workflow_actions = []
    for action_name in action_names:
        live_action = fr.get(
            "/api/resource/" + quote("Workflow Action Master") + "/" + quote(action_name)
        )
        workflow_actions.append({"name": live_action.get("name") or action_name})

    return workflow_states, workflow_actions, workflow


def build_roles_setup() -> list:
    rows = fr.get_list(
        "Role",
        ["name", "desk_access", "disabled", "two_factor_auth"],
        filters=[["name", "like", "Gravure%"]],
        limit=0,
    )
    roles = []
    for row in sorted(rows, key=lambda r: r["name"]):
        live = fr.get("/api/resource/Role/" + quote(row["name"]))
        entry = {
            "role_name": live.get("name") or row["name"],
            "desk_access": int(live.get("desk_access") or 0),
            "disabled": int(live.get("disabled") or 0),
            "two_factor_auth": int(live.get("two_factor_auth") or 0),
        }
        if live.get("description"):
            entry["description"] = live.get("description")
        roles.append(entry)
    return roles


def build_settings_setup(doctype_meta: dict) -> dict:
    live = fr.get(
        "/api/resource/" + quote("Gravure Settings") + "/" + quote("Gravure Settings")
    )
    field_names = {
        f.get("fieldname")
        for f in (doctype_meta.get("fields") or [])
        if f.get("fieldtype") not in ("Section Break", "Column Break", "Tab Break", "HTML", "Table")
    }
    settings = {}
    for field in sorted(field_names):
        if field in RUNTIME_SETTINGS_FIELDS or field == "forge_actions":
            continue
        value = live.get(field)
        if value in (None, ""):
            continue
        settings[field] = value

    actions = []
    for row in sorted(live.get("forge_actions") or [], key=lambda r: r.get("idx") or 0):
        actions.append({
            "code": row.get("code") or "",
            "label": row.get("label") or "",
            "engine_workflow": row.get("engine_workflow") or "",
            "output_suffix": row.get("output_suffix") or "",
            "result_state": row.get("result_state") or "Converted",
            "active": int(row.get("active") or 0),
        })
    settings["forge_actions"] = actions
    return settings


def build_client_scripts_setup() -> tuple[list, dict]:
    rows = fr.get_list(
        "Client Script",
        ["name", "dt", "view", "enabled", "module", "script"],
        filters=[["dt", "=", "Gravure Job"]],
        limit=0,
    )
    scripts = []
    files = {}
    for row in sorted(rows, key=lambda r: r["name"]):
        slug = row["name"].lower().replace(" ", "_").replace("-", "_")
        filename = f"{slug}.js"
        entry = {
            "name": row["name"],
            "dt": row["dt"],
            "view": row.get("view") or "Form",
            "enabled": int(row.get("enabled") or 0),
            "file": f"client_scripts/{filename}",
        }
        scripts.append(entry)
        files[filename] = row.get("script") or ""
    return scripts, files


def serialise(payload: dict) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="report drift only, do not write")
    args = ap.parse_args()

    DOCTYPE_DIR.mkdir(parents=True, exist_ok=True)
    changed = 0

    doctype_metas = {}
    for doctype, folder in DOCTYPES.items():
        live = fetch_doctype(doctype)
        doctype_metas[doctype] = live
        payload = app_doctype_payload(doctype, live)
        text = serialise(payload)
        target_dir = DOCTYPE_DIR / folder
        target = target_dir / f"{folder}.json"

        if args.check:
            existing = target.read_text(encoding="utf-8") if target.exists() else ""
            status = "OK" if existing == text else "DRIFT"
            print(f"{status:5} {doctype} -> {target.relative_to(ROOT)}")
            if existing != text:
                changed += 1
            continue

        target_dir.mkdir(parents=True, exist_ok=True)
        init = target_dir / "__init__.py"
        if not init.exists():
            init.write_text("", encoding="utf-8")
        old = target.read_text(encoding="utf-8") if target.exists() else ""
        if old != text:
            target.write_text(text, encoding="utf-8", newline="\n")
            changed += 1
            print(f"WROTE {doctype} -> {target.relative_to(ROOT)}")
        else:
            print(f"OK    {doctype} -> {target.relative_to(ROOT)}")

    workflow_states, workflow_actions, workflow = build_workflow_setup()
    setup = {
        "roles": build_roles_setup(),
        "workflow_states": workflow_states,
        "workflow_actions": workflow_actions,
        "workflow": workflow,
        "settings": build_settings_setup(doctype_metas["Gravure Settings"]),
        "client_scripts": [],
    }
    scripts, script_files = build_client_scripts_setup()
    setup["client_scripts"] = scripts
    setup_text = serialise(setup)

    if args.check:
        existing = DATA_FILE.read_text(encoding="utf-8") if DATA_FILE.exists() else ""
        status = "OK" if existing == setup_text else "DRIFT"
        print(f"{status:5} setup -> {DATA_FILE.relative_to(ROOT)}")
        if existing != setup_text:
            changed += 1
        for filename, text in script_files.items():
            target = CLIENT_SCRIPT_DIR / filename
            existing = target.read_text(encoding="utf-8") if target.exists() else ""
            status = "OK" if existing == text else "DRIFT"
            print(f"{status:5} script -> {target.relative_to(ROOT)}")
            if existing != text:
                changed += 1
    else:
        DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
        old = DATA_FILE.read_text(encoding="utf-8") if DATA_FILE.exists() else ""
        if old != setup_text:
            DATA_FILE.write_text(setup_text, encoding="utf-8", newline="\n")
            changed += 1
            print(f"WROTE setup -> {DATA_FILE.relative_to(ROOT)}")
        else:
            print(f"OK    setup -> {DATA_FILE.relative_to(ROOT)}")
        CLIENT_SCRIPT_DIR.mkdir(parents=True, exist_ok=True)
        for filename, text in script_files.items():
            target = CLIENT_SCRIPT_DIR / filename
            old = target.read_text(encoding="utf-8") if target.exists() else ""
            if old != text:
                target.write_text(text, encoding="utf-8", newline="\n")
                changed += 1
                print(f"WROTE script -> {target.relative_to(ROOT)}")

    if args.check and changed:
        print(f"\n{changed} file(s) differ from live.")
        return 1
    if args.check:
        print("\nAll exported files match live.")
    else:
        print(f"\n{changed} file(s) written.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
