# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import now_datetime

from omnexa_eng_workflow_engine.workflow_template_engine import (
	SCOPE_LINK_FIELDS,
	effective_graph,
	inheritance_chain,
	merge_graphs,
	parse_graph,
	publish_template,
	retire_template,
	validate_graph,
)
from omnexa_accounting.utils.enterprise_codes import ensure_invoice_name


class WorkflowTemplate(Document):

	def autoname(self):
		ensure_invoice_name(self, prefix="WFT-", digits=5)
	def validate(self):
		self._validate_code_version_unique()
		self._validate_scope_link()
		self._validate_inheritance()
		self._validate_graph()
		self._guard_published_immutable()

	def _validate_code_version_unique(self):
		if not self.template_code or not self.version:
			return
		existing = frappe.db.sql(
			"SELECT name FROM `tabWorkflow Template` WHERE template_code = %s AND version = %s AND name != %s",
			(self.template_code, self.version, self.name or ""),
			pluck="name",
		)
		if existing:
			frappe.throw(
				_("Version {0} already exists for template code {1}.").format(self.version, self.template_code),
				title=_("Version"),
			)

	def _validate_scope_link(self):
		if self.scope in SCOPE_LINK_FIELDS:
			field = SCOPE_LINK_FIELDS[self.scope]
			if not self.get(field):
				frappe.throw(
					_("Scope {0} requires the {1} field to be set.").format(self.scope, field.replace("_", " ").title()),
					title=_("Scope"),
				)

	def _validate_inheritance(self):
		if not self.inherits_from or self.inherits_from == self.name:
			return
		parent = frappe.db.get_value(
			"Workflow Template", self.inherits_from, ["status", "applies_to_doctype"], as_dict=True
		)
		if not parent:
			frappe.throw(_("Parent template {0} does not exist.").format(self.inherits_from), title=_("Inheritance"))
		if parent.status != "Published":
			frappe.throw(
				_("Parent template {0} must be Published before it can be inherited.").format(self.inherits_from),
				title=_("Inheritance"),
			)
		if parent.applies_to_doctype != self.applies_to_doctype:
			frappe.throw(
				_("Parent template targets {0} but this template targets {1}.").format(
					parent.applies_to_doctype, self.applies_to_doctype
				),
				title=_("Inheritance"),
			)
		# cycle check via DB chain (self.name may be __islocal on insert)
		if self.name and self.name != "__islocal":
			chain = inheritance_chain(self.inherits_from)
			if self.name in chain:
				frappe.throw(_("Inheritance cycle detected."), title=_("Inheritance"))

	def _validate_graph(self):
		if not self.graph_json:
			if self.status == "Published":
				frappe.throw(_("Cannot publish a template without a graph."), title=_("Graph"))
			return
		try:
			graph = parse_graph(self.graph_json)
		except (ValueError, TypeError) as e:
			frappe.throw(_("Invalid graph JSON: {0}").format(e), title=_("Graph"))
		# full structural check only when publishing; drafts may be partial
		if self.status == "Published":
			eff = merge_graphs(effective_graph(self.inherits_from) if self.inherits_from else {"states": [], "transitions": []}, graph)
			validate_graph(eff, self.applies_to_doctype)

	def _guard_published_immutable(self):
		if self.is_new() or not self.name or self.name == "__islocal":
			return
		old = self.get_doc_before_save()
		if not old or old.status != "Published":
			return
		if self.status == "Published":
			for field in ("graph_json", "applies_to_doctype", "workflow_state_field",
						  "inherits_from", "scope", "activity", "company", "branch", "project"):
				if self._canon(self.get(field)) != self._canon(old.get(field)):
					frappe.throw(
						_("Published template is immutable — create a new version instead of editing {0}.").format(field),
						title=_("Immutable"),
					)

	@staticmethod
	def _canon(value):
		"""Canonical form for field comparison — JSON fields round-trip as str."""
		if isinstance(value, str):
			try:
				value = json.loads(value)
			except ValueError:
				pass
		if isinstance(value, (dict, list)):
			return json.dumps(value, sort_keys=True, default=str)
		return value or ""

	# --- actions ---------------------------------------------------------

	def publish(self):
		"""Materialize effective graph into a Frappe Workflow (idempotent)."""
		if self.status == "Retired":
			frappe.throw(_("Retired templates cannot be published."), title=_("Status"))
		if self.status != "Published":
			self.status = "Published"
			self.published_at = now_datetime()
			# validate immutability only applies to already-Published docs
			self.save()
		workflow_name = publish_template(self)
		self.db_set("published_workflow", workflow_name, update_modified=False)
		frappe.msgprint(_("Published Frappe Workflow: {0}").format(workflow_name), indicator="green")
		return workflow_name

	def retire(self):
		retire_template(self)
		self.db_set("status", "Retired", update_modified=False)
		frappe.msgprint(_("Template retired; published workflow deactivated."), indicator="orange")

	def new_version(self):
		"""Clone this template as the next Draft version (same template_code)."""
		if self.status == "Draft":
			frappe.throw(_("Only Published/Retired templates need a new version."), title=_("Version"))
		data = self.as_dict()
		for k in ("name", "creation", "modified", "modified_by", "owner", "docstatus",
				  "idx", "published_workflow", "published_at"):
			data.pop(k, None)
		max_version = frappe.db.sql(
			"SELECT COALESCE(MAX(version), 0) FROM `tabWorkflow Template` WHERE template_code = %s",
			(self.template_code,),
		)[0][0]
		data["version"] = max_version + 1
		data["status"] = "Draft"
		data["__islocal"] = 1
		clone = frappe.get_doc(data)
		clone.insert()
		return clone.name


@frappe.whitelist()
def publish_workflow_template(name: str) -> str:
	doc = frappe.get_doc("Workflow Template", name)
	doc.check_permission("write")
	return doc.publish()


@frappe.whitelist()
def retire_workflow_template(name: str) -> None:
	doc = frappe.get_doc("Workflow Template", name)
	doc.check_permission("write")
	doc.retire()


@frappe.whitelist()
def new_workflow_template_version(name: str) -> str:
	doc = frappe.get_doc("Workflow Template", name)
	doc.check_permission("write")
	return doc.new_version()


@frappe.whitelist()
def preview_effective_graph(name: str) -> dict:
	"""Return the merged effective graph for designer/preview UIs."""
	doc = frappe.get_doc("Workflow Template", name)
	doc.check_permission("read")
	graph = effective_graph(name)
	return {"states": graph["states"], "transitions": graph["transitions"]}


@frappe.whitelist(methods=["POST"])
def save_workflow_template_graph(name: str, graph_json) -> dict:
	"""Persist graph_json on a Draft template (Published is immutable)."""
	doc = frappe.get_doc("Workflow Template", name)
	doc.check_permission("write")
	if doc.status != "Draft":
		frappe.throw(
			_("Only Draft templates can be edited; create a new version instead."),
			title=_("Read-only"),
		)
	if isinstance(graph_json, str):
		graph_json = json.loads(graph_json)
	doc.graph_json = graph_json
	doc.save()
	return {"ok": True, "name": doc.name, "status": doc.status}
