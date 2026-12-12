# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt
"""Built-in node handlers — control, data, calc, comm, approval."""
from __future__ import annotations

import json

import frappe

from omnexa_eng_workflow_engine.engine import registry
from omnexa_eng_workflow_engine.engine.conditions import eval_expression
from omnexa_eng_workflow_engine.engine.formulas import evaluate_formula


def _cfg(node):
	return node.get("config") or {}


def n_log(node, ctx):
	msg = _cfg(node).get("message", "")
	frappe.logger("omnexa_workflow").info(f"[{ctx.get('__execution__')}] {node['id']}: {msg}")
	return "completed", {"logged": msg}


def n_read_record(node, ctx):
	cfg = _cfg(node)
	dt, name = cfg.get("doctype"), cfg.get("name")
	if not dt or not name:
		return "failed", {"error": "doctype/name required"}
	if not frappe.has_permission(dt, "read", doc=name):
		return "failed", {"error": f"no read permission on {dt} {name}"}
	doc = frappe.get_doc(dt, name)
	return "completed", {"record": doc.as_dict()}


def n_create_record(node, ctx):
	cfg = _cfg(node)
	dt = cfg.get("doctype")
	data = cfg.get("data") or {}
	# resolve {{path}} placeholders
	import re
	def sub(m):
		from omnexa_eng_workflow_engine.engine.conditions import _resolve_path
		return str(_resolve_path(ctx, m.group(1).strip()) or "")
	data = {k: re.sub(r"\{\{\s*([^}]+?)\s*\}\}", sub, str(v)) for k, v in data.items()}
	if not dt:
		return "failed", {"error": "doctype required"}
	if not frappe.has_permission(dt, "create"):
		return "failed", {"error": f"no create permission on {dt}"}
	doc = frappe.get_doc({"doctype": dt, **data})
	doc.insert(ignore_permissions=False)
	return "completed", {"name": doc.name, "doctype": dt}


def n_submit_doc(node, ctx):
	cfg = _cfg(node)
	dt, name = cfg.get("doctype"), cfg.get("name") or ctx.get(cfg.get("name_from_ctx", ""))
	if not dt or not name:
		return "failed", {"error": "doctype/name required"}
	if not frappe.has_permission(dt, "submit", doc=name):
		return "failed", {"error": f"no submit permission on {dt} {name}"}
	doc = frappe.get_doc(dt, name)
	doc.submit()
	return "completed", {"submitted": doc.name, "docstatus": doc.docstatus}


def n_calc(node, ctx):
	cfg = _cfg(node)
	try:
		val = evaluate_formula(cfg.get("formula", "0"), ctx)
	except Exception as e:
		return "failed", {"error": str(e)}
	out_var = cfg.get("output_var", f"calc_{node['id']}")
	ctx[out_var] = str(val)
	return "completed", {out_var: str(val)}


def n_condition(node, ctx):
	cfg = _cfg(node)
	res = eval_condition(cfg.get("condition"), ctx) if cfg.get("condition") else bool(eval_expression(cfg.get("expr", "False"), ctx))
	return ("completed", {"result": res, "branch": "true" if res else "false"})


def n_notify(node, ctx):
	cfg = _cfg(node)
	msg = cfg.get("message", "Workflow notification")
	try:
		for u in (cfg.get("users") or []):
			frappe.get_doc({"doctype": "Notification Log", "subject": cfg.get("subject", "Workflow"),
			                "email_content": msg, "for_user": u, "type": "Alert",
			                "document_type": cfg.get("document_type"), "document_name": cfg.get("document_name")}).insert(ignore_permissions=True)
	except Exception:
		pass
	return "completed", {"notified": cfg.get("users") or []}


def n_human_task(node, ctx):
	cfg = _cfg(node)
	task = frappe.get_doc({
		"doctype": "Omnexa Workflow Human Task",
		"execution": ctx.get("__execution__"), "node_id": node["id"],
		"task_type": cfg.get("task_type", "Approval"),
		"assignee_type": cfg.get("assignee_type", "User"),
		"assignee": cfg.get("assignee", ""),
		"status": "Pending",
	})
	task.insert(ignore_permissions=True)
	return "waiting", {"task": task.name, "assignee": task.assignee}


def n_subworkflow(node, ctx):
	cfg = _cfg(node)
	from omnexa_eng_workflow_engine.engine.executor import run_workflow
	name = run_workflow(cfg.get("workflow"), context={k: v for k, v in ctx.items() if not k.startswith("__")},
	                    trigger_source="SubWorkflow", input_data=cfg.get("input"), sync=False)
	return "completed", {"sub_execution": name}


def n_stop(node, ctx):
	return "completed", {"stopped": True, "reason": _cfg(node).get("reason", "")}


def register_builtins():
	C = "Control"
	register = registry.register
	register("log", "Utility", "Log", n_log, [{"field":"message","fieldtype":"Data","label":"Message"}])
	register("read_record", "Data", "Read Record", n_read_record,
		 [{"field":"doctype","fieldtype":"Link","options":"DocType","label":"DocType","reqd":1},
		  {"field":"name","fieldtype":"Data","label":"Document Name","reqd":1}])
	register("create_record", "Data", "Create Record", n_create_record,
		 [{"field":"doctype","fieldtype":"Link","options":"DocType","label":"DocType","reqd":1},
		  {"field":"data","fieldtype":"Code","options":"JSON","label":"Field Data"}])
	register("submit_doc", "Action", "Submit Document", n_submit_doc,
		 [{"field":"doctype","fieldtype":"Link","options":"DocType","label":"DocType","reqd":1},
		  {"field":"name","fieldtype":"Data","label":"Document Name"},
		  {"field":"name_from_ctx","fieldtype":"Data","label":"Context Key for Name"}])
	register("calc", "Calculation", "Calculate", n_calc,
		 [{"field":"formula","fieldtype":"Code","label":"Formula (use {{path}} or var names)","reqd":1},
		  {"field":"output_var","fieldtype":"Data","label":"Output Variable"}])
	register("condition", "Control", "Condition", n_condition,
		 [{"field":"condition","fieldtype":"Code","options":"JSON","label":"Condition JSON"},
		  {"field":"expr","fieldtype":"Data","label":"Expression"}])
	register("notify", "Communication", "Notify", n_notify,
		 [{"field":"users","fieldtype":"Small Text","label":"Users (comma-sep)"},
		  {"field":"message","fieldtype":"Small Text","label":"Message"},
		  {"field":"subject","fieldtype":"Data","label":"Subject"}])
	register("human_task", "Approval", "Human Task / Approval", n_human_task,
		 [{"field":"task_type","fieldtype":"Select","options":"\nApproval\nUser Task\nReview","label":"Task Type"},
		  {"field":"assignee_type","fieldtype":"Select","options":"\nUser\nRole","label":"Assignee Type"},
		  {"field":"assignee","fieldtype":"Data","label":"Assignee"}])
	register("subworkflow", "Control", "Call Sub-Workflow", n_subworkflow,
		 [{"field":"workflow","fieldtype":"Link","options":"Omnexa Workflow","label":"Workflow","reqd":1},
		  {"field":"input","fieldtype":"Code","options":"JSON","label":"Input"}])
	register("stop", "Control", "Stop", n_stop, [{"field":"reason","fieldtype":"Data","label":"Reason"}])


register_builtins()
