import frappe

ROLES = [
	("Gravure Intake", "Gravure intake: create jobs, receive artwork"),
	("Gravure Prepress", "Gravure prepress: AE tickets, trap values"),
	("Gravure Imaging", "Gravure imaging: Photoshop steps"),
	("Gravure QC", "Gravure QC: compare and sign off"),
	("Gravure CS", "Gravure customer service: proofs and approvals"),
	("Gravure Engraving", "Gravure engraving: cylinder output"),
	("Gravure Worker", "Machine role: the NAS worker only"),
	("Gravure Viewer", "Read-only access"),
]


def after_install():
	create_roles()
	frappe.db.commit()


def create_roles():
	for name, description in ROLES:
		if frappe.db.exists("Role", name):
			continue
		frappe.get_doc({
			"doctype": "Role",
			"role_name": name,
			"desk_access": 1,
			"description": description,
		}).insert(ignore_permissions=True, ignore_mandatory=True)
