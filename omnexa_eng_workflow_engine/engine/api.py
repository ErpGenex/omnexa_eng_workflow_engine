import json
import frappe
from omnexa_eng_workflow_engine.engine.executor import run_workflow


@frappe.whitelist()
def run(workflow: str, input_json: str | None = None):
	"""Manually execute a published workflow (permission-checked)."""
	if not frappe.has_permission("Omnexa Workflow", "read", workflow):
		frappe.throw("No permission", frappe.PermissionError)
	data = json.loads(input_json) if input_json else None
	return run_workflow(workflow, input_data=data, trigger_source="Manual")


@frappe.whitelist()
def node_catalog():
	from omnexa_eng_workflow_engine.engine import registry
	return [{"key": k, **{kk: v[kk] for kk in ("category","label","icon","config_schema","outputs") if kk in v}}
	        for k, v in registry.all_nodes().items()]


@frappe.whitelist()
def validate_definition(definition_json: str):
	"""Server-side validation for the designer."""
	try:
		d = json.loads(definition_json)
	except Exception as e:
		return {"valid": False, "errors": [f"Invalid JSON: {e}"]}
	from omnexa_eng_workflow_engine.engine import registry
	errs = []
	ids = set()
	for n in d.get("nodes", []):
		if n["id"] in ids: errs.append(f"Duplicate node id {n['id']}")
		ids.add(n["id"])
		if not registry.get(n.get("type")):
			errs.append(f"Unknown node type: {n.get('type')}")
	known = {e.get("from") for e in d.get("edges", [])}
	for e in d.get("edges", []):
		if e.get("from") not in ids or e.get("to") not in ids:
			errs.append(f"Edge references missing node: {e}")
	if not any(n.get("type") == "start" for n in d.get("nodes", [])):
		errs.append("No start node")
	if not any(n.get("type") == "end" for n in d.get("nodes", [])):
		errs.append("No end node (warning-level)")
	return {"valid": not errs, "errors": errs}
