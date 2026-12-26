"""Static checks for the gravure_automation Frappe app.

Runs without Frappe or a bench install: validates DocType JSON structure,
field_order integrity, child-table links, permission roles, exported setup data
and Python syntax.
"""

import json
import py_compile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent / "frappe_app" / "gravure_automation"
APP = ROOT / "gravure_automation"
PKG = APP / "gravure_automation"
DOCTYPES = PKG / "doctype"
SETUP_PATH = APP / "data" / "setup.json"

REQUIRED_KEYS = ["doctype", "name", "module", "field_order", "fields", "permissions"]

EXPECTED_DOCTYPES = {
    "Gravure Job": 76,
    "Gravure File": 14,
    "Gravure Param": 5,
    "Gravure Stage": 9,
    "Gravure Settings": 34,
    "Forge Pass": 24,
    "Forge Action": 6,
}

EXPECTED_ROLES = {
    "Gravure Intake", "Gravure Prepress", "Gravure Imaging", "Gravure QC",
    "Gravure CS", "Gravure Engraving", "Gravure Worker", "Gravure Viewer",
}

EXPECTED_STATES = {
    "Draft", "Folders Created", "Files Received", "Converted", "Prepress",
    "Internal QC", "Awaiting Customer", "Approved", "Imposed",
    "Ready to Engrave", "Delivered", "Hold",
}

EXPECTED_CLIENT_SCRIPTS = {
    "Gravure Job Artwork Upload",
    "Gravure Job Files Tables",
    "Gravure Job Auto Refresh",
}

failures = []
checks = 0


def fail(msg):
    failures.append(msg)


def check(cond, msg):
    global checks
    checks += 1
    if not cond:
        fail(msg)


def load_doctypes():
    out = {}
    for path in sorted(DOCTYPES.glob("*/*.json")):
        if path.name.startswith("_"):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            fail(f"{path.name}: invalid JSON - {exc}")
            continue
        out[data.get("name") or path.stem] = (data, path)
    return out


def main():
    docs = load_doctypes()
    check(set(docs) == set(EXPECTED_DOCTYPES),
          f"DocTypes must be {sorted(EXPECTED_DOCTYPES)}, found {sorted(docs)}")

    setup = json.loads(SETUP_PATH.read_text(encoding="utf-8"))
    roles = {r["role_name"] for r in setup.get("roles", [])}

    for name, (doc, path) in docs.items():
        for key in REQUIRED_KEYS:
            check(key in doc, f"{name}: missing key '{key}'")
        check(doc.get("module") == "Gravure Automation",
              f"{name}: module must be Gravure Automation")
        check(doc.get("custom") == 0, f"{name}: custom must be 0")
        expected_count = EXPECTED_DOCTYPES.get(name)
        if expected_count is not None:
            check(len(doc.get("fields", [])) == expected_count,
                  f"{name}: expected {expected_count} fields, found {len(doc.get('fields', []))}")

        fieldnames = [f.get("fieldname") for f in doc.get("fields", [])]
        check(len(fieldnames) == len(set(fieldnames)), f"{name}: duplicate fieldnames")
        for fn in fieldnames:
            check(bool(fn), f"{name}: a field has no fieldname")

        for fn in doc.get("field_order", []):
            check(fn in fieldnames, f"{name}: field_order references unknown field '{fn}'")

        for fn in fieldnames:
            if fn not in doc.get("field_order", []):
                fail(f"{name}: field '{fn}' is missing from field_order")

        for f in doc.get("fields", []):
            if f.get("fieldtype") == "Table":
                child = f.get("options")
                check(child in docs, f"{name}: table field '{f['fieldname']}' -> unknown DocType '{child}'")
                if child in docs:
                    check(docs[child][0].get("istable") == 1,
                          f"{name}: '{child}' is used as a table but istable != 1")

            if f.get("fieldtype") == "Link":
                check(bool(f.get("options")), f"{name}: link field '{f['fieldname']}' has no options")

        if doc.get("istable"):
            check(doc.get("permissions") == [], f"{name}: child table should have no permissions")
        else:
            check(len(doc.get("permissions", [])) > 0, f"{name}: no permissions defined")

        perm_roles = {p.get("role") for p in doc.get("permissions", [])}
        known = roles | {"System Manager"}
        unknown = perm_roles - known
        check(not unknown, f"{name}: permissions reference roles that are not created: {sorted(unknown)}")

    job = docs.get("Gravure Job")
    if job:
        check(job[0].get("autoname") == "field:sales_order",
              "Gravure Job: autoname must be field:sales_order")
        fields = {f["fieldname"]: f for f in job[0]["fields"]}
        check(fields.get("sales_order", {}).get("unique") == 1,
              "Gravure Job: sales_order must be unique")
        check(fields.get("sales_order", {}).get("reqd") == 1,
              "Gravure Job: sales_order must be required")
        check("workflow_state" in fields, "Gravure Job: workflow_state field missing")
        check(fields.get("workflow_state", {}).get("hidden") == 1,
              "Gravure Job: workflow_state must be hidden")
        check(fields.get("workflow_state", {}).get("no_copy") == 1,
              "Gravure Job: workflow_state must be no_copy")
        check(fields.get("workflow_state", {}).get("allow_on_submit") == 1,
              "Gravure Job: workflow_state must allow_on_submit")

    settings = docs.get("Gravure Settings")
    if settings:
        check(settings[0].get("issingle") == 1, "Gravure Settings: must be a Single DocType")
        fields = {f["fieldname"]: f for f in settings[0]["fields"]}
        check(fields.get("allowed_root_name", {}).get("default") == "KGAUTOMATION",
              "Gravure Settings: allowed_root_name default must be KGAUTOMATION")
        check(fields.get("rules_verified", {}).get("fieldtype") == "Check",
              "Gravure Settings: rules_verified must be a Check field")

    forge_action = docs.get("Forge Action")
    if forge_action:
        check(forge_action[0].get("istable") == 1, "Forge Action: must be a child table")

    # Seeded masters / workflow / settings / scripts
    check(roles == EXPECTED_ROLES,
          f"setup roles mismatch: {sorted(roles ^ EXPECTED_ROLES)}")
    state_names = {s["name"] for s in setup.get("workflow_states", [])}
    check(state_names == EXPECTED_STATES,
          f"setup workflow states mismatch: {sorted(state_names ^ EXPECTED_STATES)}")
    action_names = {a["name"] for a in setup.get("workflow_actions", [])}
    check(len(action_names) == 14, f"setup workflow actions: expected 14, found {len(action_names)}")

    wf = setup.get("workflow", {})
    check(wf.get("name") == "Gravure Prepress", "setup workflow name must be Gravure Prepress")
    check(wf.get("document_type") == "Gravure Job", "setup workflow document_type must be Gravure Job")
    check(wf.get("workflow_state_field") == "workflow_state",
          "setup workflow state field must be workflow_state")
    check(len(wf.get("states", [])) == 12, "setup workflow must have 12 states")
    check(len(wf.get("transitions", [])) == 16, "setup workflow must have 16 transitions")
    transitions = {t["action"]: t for t in wf.get("transitions", [])}
    check(transitions.get("Create Folders", {}).get("condition") == 'doc.job_folder not in (None, "")',
          "Create Folders transition condition mismatch")

    settings_values = setup.get("settings", {})
    expected_settings = {
        "nas_root": "/share/KGAUTOMATION",
        "allowed_root_name": "KGAUTOMATION",
        "nas_smb_root": "\\\\KREATIV\\KGAUTOMATION",
        "erp_url": "https://krunal.kreativgravures.com",
        "forge_station": "AE-MASTER-01",
        "forge_inbox": "/share/FORGE_STAGING/inbox",
        "forge_outbox": "/share/FORGE_STAGING/outbox",
        "scan_interval_seconds": 15,
        "worker_poll_seconds": 15,
        "forge_enabled": 1,
    }
    for key, value in expected_settings.items():
        check(settings_values.get(key) == value,
              f"setup settings {key}: expected {value!r}, found {settings_values.get(key)!r}")
    forge_actions = settings_values.get("forge_actions", [])
    check([(a.get("code"), a.get("label")) for a in forge_actions] ==
          [("process", "Process"), ("separation", "Separation")],
          "setup forge_actions must contain process and separation")
    check("worker_last_seen" not in settings_values,
          "setup must not seed runtime worker_last_seen")
    check("worker_last_error" not in settings_values,
          "setup must not seed runtime worker_last_error")

    scripts = {s["name"] for s in setup.get("client_scripts", [])}
    check(scripts == EXPECTED_CLIENT_SCRIPTS,
          f"setup client scripts mismatch: {sorted(scripts ^ EXPECTED_CLIENT_SCRIPTS)}")
    for entry in setup.get("client_scripts", []):
        p = APP / entry["file"]
        check(p.is_file() and p.stat().st_size > 0, f"client script file missing/empty: {entry['file']}")

    # install.py must seed everything and never touch transactional records
    install_src = (APP / "install.py").read_text(encoding="utf-8")
    for fn_name in ("create_roles", "create_workflow_masters", "create_workflow",
                    "seed_settings", "seed_client_scripts"):
        check(f"def {fn_name}" in install_src, f"install.py: {fn_name} missing")
    check('"Gravure Job"' not in install_src.split("def seed_client_scripts")[0].replace(
        '"document_type": workflow["document_type"]', ""),
        "install.py should not hard-code Gravure Job records")

    # python syntax
    py_files = sorted(ROOT.rglob("*.py"))
    for p in py_files:
        try:
            py_compile.compile(str(p), doraise=True, cfile=str(p) + ".pyc")
        except py_compile.PyCompileError as exc:
            fail(f"{p.relative_to(ROOT)}: {exc}")
    for p in ROOT.rglob("*.pyc"):
        p.unlink()

    # controllers
    job_controller = (DOCTYPES / "gravure_job" / "gravure_job.py").read_text(encoding="utf-8")
    for method in ("queue_stage", "pass_separation", "reject_separation",
                   "get_separation_report", "get_output_folder_path"):
        check(f"def {method}" in job_controller, f"gravure_job.py: {method} missing")
    check("provenance_problems" not in job_controller,
          "gravure_job.py: stale provenance guard references removed fields")
    settings_controller = (DOCTYPES / "gravure_settings" / "gravure_settings.py").read_text(encoding="utf-8")
    check("allowed_root_name" in settings_controller and "frappe.throw" in settings_controller,
          "gravure_settings.py: root guard missing")
    check(not (DOCTYPES / "gravure_job" / "gravure_job.js").exists(),
          "gravure_job.js should not add UI that is not on the live site")

    print(f"{checks} checks run")
    if failures:
        print(f"\nFAIL ({len(failures)})")
        for f in failures:
            print("  -", f)
        return 1
    print("All frappe app checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
