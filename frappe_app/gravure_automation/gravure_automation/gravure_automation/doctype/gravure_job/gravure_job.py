import frappe
from frappe import _
from frappe.model.document import Document


# Parameters that must have a verified source before a job may be submitted.
# A value with no provenance - or provenance of UNKNOWN - stops the job here.
REQUIRED_PARAMS = {
	"screen_ruling": "Screen ruling",
	"cell_depth": "Cell depth",
	"cell_angle": "Cell angle",
	"wall_angle": "Wall angle",
	"cell_shape": "Cell shape",
	"cylinder_dia": "Cylinder dia",
	"trap_width": "Trap",
	"choke": "Choke",
	"mirror": "Print side",
}

VALID_SOURCES = ("SOURCE", "DERIVED")


class GravureJob(Document):
	def validate(self):
		self.pull_sales_order()
		problems = self.provenance_problems()
		# A draft must stay saveable - the job exists and is visibly blocked.
		# The hard stop is before_submit.
		if problems:
			frappe.msgprint(
				_("Blocked from submit: {0}").format(
					", ".join(p["label"] for p in problems)
				),
				title=_("Provenance incomplete"),
				indicator="orange",
			)

	def before_submit(self):
		problems = self.provenance_problems()
		if problems:
			lines = "<br>".join(
				f"{p['label']} - {p['reason']}" for p in problems
			)
			frappe.throw(
				_("Cannot submit: the following parameters have no verified source."
				  "<br><br>{0}").format(lines),
				title=_("Provenance incomplete"),
			)

	def provenance_problems(self):
		"""Return a list of {field, label, reason}.

		No default is ever applied. A missing value is reported, never filled.
		"""
		rows = {r.parameter: r for r in (self.provenance or [])}
		problems = []

		for field, label in REQUIRED_PARAMS.items():
			value = self.get(field)
			has_value = value not in (None, "")
			row = rows.get(field)

			if not has_value:
				problems.append({
					"field": field,
					"label": label,
					"reason": _("value is missing - no source, no default"),
				})
				continue

			if not row:
				problems.append({
					"field": field,
					"label": label,
					"reason": _("has a value but no provenance row"),
				})
				continue

			if row.source not in VALID_SOURCES:
				problems.append({
					"field": field,
					"label": label,
					"reason": _("source is {0}").format(row.source or "blank"),
				})
				continue

			if row.source == "DERIVED" and not row.rule_id:
				problems.append({
					"field": field,
					"label": label,
					"reason": _("derived value has no rule id"),
				})

		return problems

	def pull_sales_order(self):
		"""Mirror the Sales Order fields. Never invents a value."""
		if not self.sales_order:
			return
		so = frappe.db.get_value(
			"Sales Order",
			self.sales_order,
			["customer", "transaction_date"],
			as_dict=True,
		)
		if not so:
			frappe.throw(
				_("Sales Order {0} does not exist.").format(self.sales_order)
			)
		self.customer = so.customer
		self.order_date = so.transaction_date


@frappe.whitelist()
def queue_stage(job, stage, mode="AUTO", owner_role=None, tool=None):
	"""Append a PENDING stage row.

	Until the worker exists this records intent only. It deliberately does not
	report success for work that has not happened.
	"""
	doc = frappe.get_doc("Gravure Job", job)
	doc.check_permission("write")

	row = doc.append("stages", {
		"stage": stage,
		"mode": mode,
		"owner_role": owner_role,
		"tool": tool,
		"state": "PENDING",
	})
	doc.save(ignore_permissions=True)

	frappe.msgprint(
		_("Stage '{0}' queued. No worker is connected yet, so nothing has run.")
		.format(stage),
		indicator="blue",
		alert=True,
	)
	return {"stage": row.name, "state": row.state}
