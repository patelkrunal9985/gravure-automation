import os

import frappe
from frappe import _
from frappe.model.document import Document


class GravureSettings(Document):
	def validate(self):
		# The root guard is not configurable into something unsafe. This mirrors
		# agent/main.py, which refuses any root folder not named KGAUTOMATION.
		if (self.allowed_root_name or "") != "KGAUTOMATION":
			frappe.throw(
				_("Allowed root name must stay 'KGAUTOMATION'. "
				  "A different root would let writes escape the automation folder.")
			)

		root = (self.nas_root or "").rstrip("/")
		if not root:
			return
		leaf = os.path.basename(root)
		if leaf != self.allowed_root_name:
			frappe.throw(
				_("NAS root '{0}' ends in '{1}', not '{2}'.").format(
					root, leaf, self.allowed_root_name
				)
			)
