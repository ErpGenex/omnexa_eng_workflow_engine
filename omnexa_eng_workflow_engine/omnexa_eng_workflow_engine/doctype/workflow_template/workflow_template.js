// Copyright (c) 2026, Omnexa and contributors
// License: MIT. See license.txt

frappe.ui.form.on("Workflow Template", {
	refresh(frm) {
		if (frm.doc.status === "Draft") {
			frm.add_custom_button(__("Publish"), () => {
				frappe.call({
					method: "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.workflow_template.workflow_template.publish_workflow_template",
					args: { name: frm.doc.name },
					freeze: true,
					freeze_message: __("Publishing workflow template..."),
					callback: () => frm.reload_doc(),
				});
			}, __("Actions"));
		}
		if (frm.doc.status === "Published") {
			frm.add_custom_button(__("New Version"), () => {
				frappe.call({
					method: "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.workflow_template.workflow_template.new_workflow_template_version",
					args: { name: frm.doc.name },
					freeze: true,
					freeze_message: __("Creating new version..."),
					callback: (r) => {
						if (r.message) frappe.set_route("Form", "Workflow Template", r.message);
					},
				});
			}, __("Actions"));
			frm.add_custom_button(__("Retire"), () => {
				frappe.confirm(
					__("Retire this template and deactivate its published workflow?"),
					() => {
						frappe.call({
							method: "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.workflow_template.workflow_template.retire_workflow_template",
							args: { name: frm.doc.name },
							freeze: true,
							callback: () => frm.reload_doc(),
						});
					}
				);
			}, __("Actions"));
		}
	},
});
