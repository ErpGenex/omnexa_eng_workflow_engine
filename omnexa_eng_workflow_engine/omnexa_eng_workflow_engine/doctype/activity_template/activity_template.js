// Copyright (c) 2026, Omnexa and contributors
// License: MIT. See license.txt

frappe.ui.form.on("Activity Template", {
	refresh(frm) {
		if (frm.doc.status === "Draft") {
			frm.add_custom_button(__("Publish"), () => {
				frappe.call({
					method: "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.activity_template.activity_template.publish_activity_template",
					args: { name: frm.doc.name },
					freeze: true,
					freeze_message: __("Publishing activity template..."),
					callback: () => frm.reload_doc(),
				});
			}, __("Actions"));
		}
		if (frm.doc.status === "Published") {
			frm.add_custom_button(__("New Version"), () => {
				frappe.call({
					method: "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.activity_template.activity_template.new_activity_template_version",
					args: { name: frm.doc.name },
					freeze: true,
					freeze_message: __("Creating new version..."),
					callback: (r) => {
						if (r.message) frappe.set_route("Form", "Activity Template", r.message);
					},
				});
			}, __("Actions"));
			frm.add_custom_button(__("Retire"), () => {
				frappe.confirm(
					__("Retire this activity template?"),
					() => {
						frappe.call({
							method: "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.activity_template.activity_template.retire_activity_template",
							args: { name: frm.doc.name },
							freeze: true,
							callback: () => frm.reload_doc(),
						});
					}
				);
			}, __("Actions"));
		}
		frm.add_custom_button(__("Export"), () => {
			frappe.call({
				method: "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.activity_template.activity_template.export_activity_template",
				args: { name: frm.doc.name },
				callback: (r) => {
					if (!r.message) return;
					const blob = new Blob([JSON.stringify(r.message, null, 2)], { type: "application/json" });
					const a = document.createElement("a");
					a.href = URL.createObjectURL(blob);
					a.download = `activity-template-${frm.doc.name}.json`;
					a.click();
				},
			});
		}, __("Actions"));
	},
});
