import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now

import json
import os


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


@frappe.whitelist()
def pass_separation(job):
	"""Mark the separation review as Passed."""
	doc = frappe.get_doc("Gravure Job", job)
	doc.check_permission("write")

	doc.separation_review_status = "Passed"
	doc.separation_reviewed_by = frappe.session.user
	doc.separation_reviewed_on = now()
	doc.save(ignore_permissions=True)

	frappe.msgprint(
		_("Separation review marked Passed."),
		indicator="green",
		alert=True,
	)
	return {"status": "Passed"}


@frappe.whitelist()
def reject_separation(job, reason):
	"""Mark the separation review as Rejected with a reason."""
	doc = frappe.get_doc("Gravure Job", job)
	doc.check_permission("write")

	doc.separation_review_status = "Rejected"
	doc.separation_reviewed_by = frappe.session.user
	doc.separation_reviewed_on = now()
	doc.separation_review_reason = reason or ""
	doc.save(ignore_permissions=True)

	frappe.msgprint(
		_("Separation review marked Rejected."),
		indicator="red",
		alert=True,
	)
	return {"status": "Rejected"}


@frappe.whitelist()
def get_separation_report(job):
	"""Return the separation validation report as HTML."""
	doc = frappe.get_doc("Gravure Job", job)
	doc.check_permission("read")

	report_path = doc.separation_report_file or ""
	if not report_path:
		return {"ok": False, "error": "No separation report file recorded on this job."}

	if not os.path.isfile(report_path):
		return {"ok": False, "error": f"Separation report not found on NAS: {report_path}"}

	try:
		with open(report_path, "r", encoding="utf-8") as fh:
			report = json.load(fh)
	except (OSError, ValueError) as exc:
		return {"ok": False, "error": f"Cannot read separation report: {exc}"}

	lines = [
		"<h3>Separation Report</h3>",
		f"<p><b>Job:</b> {job}</p>",
		f"<p><b>Status:</b> {'OK' if report.get('ok') else 'FAILED'}</p>",
	]

	errors = report.get("errors") or []
	if errors:
		lines.append("<h4>Errors</h4><ul>")
		for e in errors:
			lines.append(f"<li>{e}</li>")
		lines.append("</ul>")

	warnings = report.get("warnings") or []
	if warnings:
		lines.append("<h4>Warnings</h4><ul>")
		for w in warnings:
			lines.append(f"<li>{w}</li>")
		lines.append("</ul>")

	result = report.get("result") or {}
	if result:
		lines.append("<h4>Result</h4><ul>")
		lines.append(f"<li>Pages: {result.get('pages', '-')}</li>")
		lines.append(f"<li>Separations: {len(result.get('separations') or [])}</li>")
		lines.append(f"<li>DeviceN sets: {len(result.get('device_n_sets') or [])}</li>")
		lines.append(
			f"<li>ForgePlate resources: {result.get('forgeplate_resources', 0)}</li>"
		)
		lines.append(
			f"<li>ForgePlate literal: {result.get('forgeplate_literal', 0)}</li>"
		)
		lines.append("</ul>")

	expected = report.get("expected_inks") or []
	if expected:
		lines.append("<h4>Expected inks</h4><ul>")
		for item in expected:
			lines.append(
				f"<li>{item.get('ink', '-')} (cylinder {item.get('cylinder', '-')})</li>"
			)
		lines.append("</ul>")

	html = "\n".join(lines)
	return {"ok": True, "html": html}


@frappe.whitelist()
def get_output_folder_path(job):
	"""Return the folder path where the separation output was saved."""
	doc = frappe.get_doc("Gravure Job", job)
	doc.check_permission("read")

	folder = doc.job_folder or ""
	if folder:
		return {"folder_path": folder}

	# Fall back to the separation output file's parent directory
	for f in (doc.files or []):
		full_path = f.get("full_path") or ""
		if full_path and "separation" in str(f.get("name", "")).lower():
			return {"folder_path": os.path.dirname(full_path)}

	return {"ok": False, "error": "No output folder path recorded on this job."}
