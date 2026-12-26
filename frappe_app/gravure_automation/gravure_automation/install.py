"""Seed the Gravure Automation masters, settings and client scripts on install.

Everything seeded here comes from the verified live site export in
``data/setup.json`` (regenerate with ``scripts/sync_live_doctypes_to_app.py``).

Idempotent and non-destructive: existing roles, workflow, settings and client
scripts are never overwritten, so installing on a site that already has them
does not change working configuration. Business records (Gravure Job,
Forge Pass) are never seeded.
"""

import json
from pathlib import Path

import frappe

APP_DIR = Path(__file__).resolve().parent


def _load_setup():
	with open(APP_DIR / "data" / "setup.json", encoding="utf-8") as fh:
		return json.load(fh)


def after_install():
	setup = _load_setup()
	create_roles(setup)
	create_workflow_masters(setup)
	create_workflow(setup)
	seed_settings(setup)
	seed_client_scripts(setup)
	frappe.db.commit()


def create_roles(setup):
	for row in setup["roles"]:
		name = row["role_name"]
		if frappe.db.exists("Role", name):
			continue
		payload = {
			"doctype": "Role",
			"role_name": name,
			"desk_access": row.get("desk_access", 1),
			"disabled": row.get("disabled", 0),
			"two_factor_auth": row.get("two_factor_auth", 0),
		}
		if row.get("description"):
			payload["description"] = row["description"]
		frappe.get_doc(payload).insert(ignore_permissions=True)


def create_workflow_masters(setup):
	for row in setup["workflow_states"]:
		name = row["name"]
		if frappe.db.exists("Workflow State", name):
			continue
		doc = frappe.get_doc({
			"doctype": "Workflow State",
			"workflow_state_name": name,
			"style": row.get("style") or "",
		})
		doc.insert(ignore_permissions=True)

	for row in setup["workflow_actions"]:
		name = row["name"]
		if frappe.db.exists("Workflow Action Master", name):
			continue
		doc = frappe.get_doc({
			"doctype": "Workflow Action Master",
			"workflow_action_name": name,
		})
		doc.insert(ignore_permissions=True)


def create_workflow(setup):
	workflow = setup["workflow"]
	if frappe.db.exists("Workflow", workflow["name"]):
		return

	doc = frappe.get_doc({
		"doctype": "Workflow",
		"workflow_name": workflow["name"],
		"document_type": workflow["document_type"],
		"workflow_state_field": workflow["workflow_state_field"],
		"is_active": workflow.get("is_active", 1),
		"override_status": workflow.get("override_status", 0),
		"send_email_alert": workflow.get("send_email_alert", 0),
		"enable_action_confirmation": workflow.get("enable_action_confirmation", 0),
		"states": workflow["states"],
		"transitions": workflow["transitions"],
	})
	doc.insert(ignore_permissions=True)


def seed_settings(setup):
	# Check fields that have no DocType defaults. On a fresh site they are empty;
	# on an already configured site at least one is filled. If the site is
	# already configured, leave it alone so existing settings are never clobbered.
	rows = frappe.db.sql(
		"select field, value from `tabSingles` where doctype = %s",
		("Gravure Settings",),
	)
	saved = {field: value for field, value in rows}
	sentinels = ("nas_smb_root", "erp_url", "forge_station", "forge_inbox", "forge_outbox")
	if any(saved.get(field) for field in sentinels):
		return

	settings = setup["settings"]
	doc = frappe.get_single("Gravure Settings")
	for field, value in settings.items():
		if field == "forge_actions":
			continue
		doc.set(field, value)

	for row in settings.get("forge_actions") or []:
		doc.append("forge_actions", dict(row))

	doc.save(ignore_permissions=True)


def seed_client_scripts(setup):
	for row in setup["client_scripts"]:
		name = row["name"]
		if frappe.db.exists("Client Script", name):
			continue
		script_path = APP_DIR / row["file"]
		script = script_path.read_text(encoding="utf-8")
		doc = frappe.get_doc({
			"doctype": "Client Script",
			"name": name,
			"dt": row["dt"],
			"view": row.get("view") or "Form",
			"enabled": row.get("enabled", 1),
			"script": script,
		})
		doc.insert(ignore_permissions=True)
