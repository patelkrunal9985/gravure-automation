frappe.ui.form.on("Gravure Job", {
	refresh(frm) {
		if (frm.is_new()) return;

		// Forge action buttons
		frm.add_custom_button(__("Create Folders"), () => {
			frappe.call({
				method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.queue_stage",
				args: { job: frm.doc.name, stage: "Create folders", mode: "AUTO", owner_role: "worker" },
				callback: () => frm.reload_doc(),
			});
		}).addClass("btn-default").css("font-size", "13px");

		frm.add_custom_button(__("Convert to PDF"), () => {
			frappe.call({
				method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.queue_stage",
				args: { job: frm.doc.name, stage: "Normalize to PDF/X", mode: "AUTO", owner_role: "AE", tool: "ArtPro+ Normalize" },
				callback: () => frm.reload_doc(),
			});
		}).addClass("btn-default").css("font-size", "13px").css("margin-right", "10px");

		frm.add_custom_button(__("Run Prepress"), () => {
			frappe.call({
				method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.queue_stage",
				args: { job: frm.doc.name, stage: "Trap / marks", mode: "AUTO", owner_role: "AE" },
				callback: () => frm.reload_doc(),
			});
		}).addClass("btn-default").css("font-size", "13px").css("margin-right", "10px");

		// Separation review gate - show only for separation action
		if (frm.doc.action_code === "separation") {
			frm.fields_dict.separation_review_status.$wrapper.show();
			frm.fields_dict.separation_reviewed_by.$wrapper.show();
			frm.fields_dict.separation_reviewed_on.$wrapper.show();
			frm.fields_dict.separation_review_reason.$wrapper.show();
			frm.fields_dict.separation_review_deadline.$wrapper.show();
			frm.fields_dict.separation_report_file.$wrapper.show();
			frm.fields_dict.separation_output_file.$wrapper.show();
			frm.fields_dict.action_code.$wrapper.show();
			frm.fields_dict.sb_sep_review.$wrapper.show();

			if (frm.doc.separation_review_status === "Pending Review") {
				frm.dashboard.set_headline(
					__("Separation review pending - review by {0}", [frm.doc.separation_review_deadline]),
					"orange"
				);

				frm.add_custom_button(__("Pass Separation"), () => {
					frappe.call({
						method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.pass_separation",
						args: { job: frm.doc.name },
						callback: () => frm.reload_doc(),
					});
				}).addClass("btn-success").css("font-size", "14px").css("padding", "8px 16px").css("margin-right", "10px");

				frm.add_custom_button(__("Reject Separation"), () => {
					frappe.prompt(
						[
							{
								label: __("Reason for rejection"),
								fieldname: "reason",
								fieldtype: "Small Text",
								reqd: 1,
								"columns": 12,
							},
						],
						(values) => {
							frappe.call({
								method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.reject_separation",
								args: { job: frm.doc.name, reason: values.reason },
								callback: () => frm.reload_doc(),
							});
						},
						__("Reject Separation"),
						__("Reject")
					).addClass("btn-danger").css("font-size", "14px").css("padding", "8px 16px");

					if (frm.doc.separation_report_file) {
						frm.add_custom_button(__("View Separation Report"), () => {
							frappe.call({
								method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.get_separation_report",
								args: { job: frm.doc.name },
								callback: (r) => {
									if (r.message && r.message.ok) {
										frappe.msgprint({
											title: __("Separation Report"),
											message: r.message.html,
											indicator: "green",
											width: "900px",
										});
									}
								},
							});
						}).addClass("btn-info").css("font-size", "14px").css("padding", "8px 16px").css("margin-right", "10px");

						frm.add_custom_button(__("Open Output Folder"), () => {
							frappe.call({
								method: "gravure_automation.gravure_automation.doctype.gravure_job.gravure_job.get_output_folder_path",
								args: { job: frm.doc.name },
								callback: (r) => {
									if (r.message && r.message.folder_path) {
										frappe.msgprint({
											title: __("Output Folder Location"),
											message: __("Folder: {0}", [r.message.folder_path]),
											indicator: "blue",
										});
										frappe.utils.copy_to_clipboard(r.message.folder_path);
										frappe.msgprint(__("Folder path copied to clipboard"));
									}
								},
							});
						}).addClass("btn-info").css("font-size", "14px").css("padding", "8px 16px");
					}
				} else if (frm.doc.separation_review_status === "Passed") {
					frm.dashboard.set_headline(__("Separation review passed"), "green");
				} else if (frm.doc.separation_review_status === "Rejected") {
					frm.dashboard.set_headline(__("Separation review rejected"), "red");
				}
			} else if (frm.doc.separation_review_status && frm.doc.separation_review_status !== "Not Required") {
				frm.fields_dict.separation_review_status.$wrapper.show();
				frm.fields_dict.separation_reviewed_by.$wrapper.show();
				frm.fields_dict.separation_reviewed_on.$wrapper.show();
				frm.fields_dict.separation_review_reason.$wrapper.show();
				frm.fields_dict.separation_review_deadline.$wrapper.show();
				frm.fields_dict.separation_report_file.$wrapper.show();
				frm.fields_dict.separation_output_file.$wrapper.show();
				frm.fields_dict.action_code.$wrapper.show();
				frm.fields_dict.sb_sep_review.$wrapper.show();
			} else {
				frm.fields_dict.sb_sep_review.$wrapper.hide();
				frm.fields_dict.separation_review_status.$wrapper.hide();
				frm.fields_dict.separation_reviewed_by.$wrapper.hide();
				frm.fields_dict.separation_reviewed_on.$wrapper.hide();
				frm.fields_dict.separation_review_reason.$wrapper.hide();
				frm.fields_dict.separation_report_file.$wrapper.hide();
				frm.fields_dict.separation_output_file.$wrapper.hide();
				frm.fields_dict.action_code.$wrapper.hide();
			}

			const problems = (frm.doc.provenance || []).filter(
				(r) => !r.source || r.source === "UNKNOWN"
			).length;
			if (problems) {
				frm.dashboard.set_headline(
					__("{0} parameter(s) have no verified source - this job cannot be submitted.", [problems]),
					"orange"
				);
			}
		}
	},
});
