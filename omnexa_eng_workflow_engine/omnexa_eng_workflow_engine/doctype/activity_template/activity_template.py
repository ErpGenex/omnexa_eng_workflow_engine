# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from omnexa_eng_workflow_engine.activity_template_engine import (
	export_template,
	import_template as engine_import,
)
from omnexa_accounting.utils.enterprise_codes import ensure_invoice_name

JSON_DOMAIN_FIELDS = (
	"account_mappings",
	"inventory_settings",
	"project_settings",
	"approval_rules",
	"kpis",
	"reports",
	"integrations",
	"localization_settings",
)


class ActivityTemplate(Document):

	def autoname(self):
		ensure_invoice_name(self, prefix="ACTIV-", digits=5)
	def validate(self):
		self._validate_code_version_unique()
		self._validate_scope()
		self._validate_inheritance()
		self._validate_json_domains()
		self._validate_required_doctypes()
		self._guard_published_immutable()

	def _validate_code_version_unique(self):
		if not self.template_code or not self.version:
			return
		existing = frappe.db.sql(
			"SELECT name FROM `tabActivity Template` WHERE template_code = %s AND version = %s AND name != %s",
			(self.template_code, self.version, self.name or ""),
			pluck="name",
		)
		if existing:
			frappe.throw(
				_("Version {0} already exists for template code {1}.").format(self.version, self.template_code),
				title=_("Version"),
			)

	def _validate_scope(self):
		if self.scope == "Company" and not self.company:
			frappe.throw(_("Scope Company requires the Company field."), title=_("Scope"))

	def _validate_inheritance(self):
		if not self.inherits_from or self.inherits_from == self.name:
			return
		parent = frappe.db.get_value("Activity Template", self.inherits_from, "status")
		if not parent:
			frappe.throw(_("Parent template {0} does not exist.").format(self.inherits_from), title=_("Inheritance"))
		if parent != "Published":
			frappe.throw(
				_("Parent template {0} must be Published before it can be inherited.").format(self.inherits_from),
				title=_("Inheritance"),
			)
		if self.name and self.name != "__islocal":
			seen, cur = set(), self.inherits_from
			while cur and cur not in seen:
				seen.add(cur)
				if cur == self.name:
					frappe.throw(_("Inheritance cycle detected."), title=_("Inheritance"))
				cur = frappe.db.get_value("Activity Template", cur, "inherits_from")

	def _validate_json_domains(self):
		for f in JSON_DOMAIN_FIELDS:
			v = self.get(f)
			if v and isinstance(v, str):
				try:
					json.loads(v)
				except ValueError:
					frappe.throw(_("{0} must be valid JSON.").format(f.replace("_", " ").title()), title=_("JSON"))

	def _validate_required_doctypes(self):
		if self.status != "Published" or not self.required_doctypes:
			return
		for line in str(self.required_doctypes).splitlines():
			name = line.strip()
			if name and not frappe.db.exists("DocType", name):
				frappe.throw(
					_("Required DocType {0} does not exist.").format(name), title=_("Required DocTypes")
				)
		if self.workflow_template:
			wf_status = frappe.db.get_value("Workflow Template", self.workflow_template, "status")
			if wf_status != "Published":
				frappe.msgprint(
					_("Linked Workflow Template {0} is not Published.").format(self.workflow_template),
					indicator="orange",
					title=_("Workflow Template"),
				)

	@staticmethod
	def _canon(value):
		if isinstance(value, str):
			try:
				value = json.loads(value)
			except ValueError:
				pass
		if isinstance(value, (dict, list)):
			return json.dumps(value, sort_keys=True, default=str)
		return value or ""

	def _guard_published_immutable(self):
		if self.is_new() or not self.name or self.name == "__islocal":
			return
		old = self.get_doc_before_save()
		if not old or old.status != "Published" or self.status != "Published":
			return
		for field in ("sector", "activity", "company", "scope", "inherits_from",
					  "required_doctypes", "roles", "workflow_template") + JSON_DOMAIN_FIELDS:
			if self._canon(self.get(field)) != self._canon(old.get(field)):
				frappe.throw(
					_("Published template is immutable — create a new version instead of editing {0}.").format(
						field.replace("_", " ")
					),
					title=_("Immutable"),
				)

	# --- lifecycle ---------------------------------------------------------

	def publish(self):
		if self.status == "Retired":
			frappe.throw(_("Retired templates cannot be published."), title=_("Status"))
		self.status = "Published"
		self.published_at = now_datetime()
		self.save()
		frappe.msgprint(_("Activity Template v{0} published.").format(self.version), indicator="green")
		return self.name

	def retire(self):
		self.db_set("status", "Retired", update_modified=False)
		frappe.msgprint(_("Activity Template retired."), indicator="orange")

	def new_version(self):
		if self.status == "Draft":
			frappe.throw(_("Only Published/Retired templates need a new version."), title=_("Version"))
		data = self.as_dict()
		for k in ("name", "creation", "modified", "modified_by", "owner", "docstatus",
				  "idx", "published_at", "__islocal"):
			data.pop(k, None)
		max_version = frappe.db.sql(
			"SELECT COALESCE(MAX(version), 0) FROM `tabActivity Template` WHERE template_code = %s",
			(self.template_code,),
		)[0][0]
		data["version"] = max_version + 1
		data["status"] = "Draft"
		data["__islocal"] = 1
		clone = frappe.get_doc(data)
		clone.insert()
		return clone.name


@frappe.whitelist()
def publish_activity_template(name: str) -> str:
	doc = frappe.get_doc("Activity Template", name)
	doc.check_permission("write")
	return doc.publish()


@frappe.whitelist()
def retire_activity_template(name: str) -> None:
	doc = frappe.get_doc("Activity Template", name)
	doc.check_permission("write")
	doc.retire()


@frappe.whitelist()
def new_activity_template_version(name: str) -> str:
	doc = frappe.get_doc("Activity Template", name)
	doc.check_permission("write")
	return doc.new_version()


@frappe.whitelist()
def preview_effective_activity_template(name: str) -> dict:
	from omnexa_eng_workflow_engine.activity_template_engine import effective_template

	doc = frappe.get_doc("Activity Template", name)
	doc.check_permission("read")
	eff = effective_template(name)
	return {"scalars": eff["scalars"], "texts": eff["texts"], "domains": eff["domains"], "chain": eff["chain"]}


@frappe.whitelist()
def compare_activity_templates(name_a: str, name_b: str) -> dict:
	from omnexa_eng_workflow_engine.activity_template_engine import compare_templates

	frappe.get_doc("Activity Template", name_a).check_permission("read")
	frappe.get_doc("Activity Template", name_b).check_permission("read")
	return compare_templates(name_a, name_b)


@frappe.whitelist()
def export_activity_template(name: str) -> dict:
	doc = frappe.get_doc("Activity Template", name)
	doc.check_permission("read")
	return export_template(name)


@frappe.whitelist()
def import_activity_template(payload_json: str) -> str:
	payload = json.loads(payload_json)
	return engine_import(payload)
