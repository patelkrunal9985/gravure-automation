frappe.ui.form.on("Gravure Job", {
	refresh(frm) {
		if (frm.is_new()) return;

		frm.add_custom_button(__("Create Folders"), () => {
			frappe.call({
				method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.queue_stage",
				args: { job: frm.doc.name, stage: "Create folders", mode: "AUTO", owner_role: "worker" },
				callback: () => frm.reload_doc(),
			});
		});

		frm.add_custom_button(__("Convert to PDF"), () => {
			frappe.call({
				method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.queue_stage",
				args: { job: frm.doc.name, stage: "Normalize to PDF/X", mode: "AUTO", owner_role: "AE", tool: "ArtPro+ Normalize" },
				callback: () => frm.reload_doc(),
			});
		});

		frm.add_custom_button(__("Run Prepress"), () => {
			frappe.call({
				method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.queue_stage",
				args: { job: frm.doc.name, stage: "Trap / marks", mode: "AUTO", owner_role: "AE" },
				callback: () => frm.reload_doc(),
			});
		});

		// Show the block state up front instead of failing on save.
		const problems = (frm.doc.provenance || []).filter(
			(r) => !r.source || r.source === "UNKNOWN"
		).length;
		if (problems) {
			frm.dashboard.set_headline(
				__("{0} parameter(s) have no verified source - this job cannot be submitted.", [problems]),
				"orange"
			);
		}
	},
});
