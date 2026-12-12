# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt
"""Workflow Execution Engine — interprets published definition_json.

Definition schema::
  {"nodes":[{"id","type","label","config":{},"x","y"}],
   "edges":[{"from","to","condition"?}]}

Execution is checkpointed per node into `Omnexa Workflow Execution Node`
so interrupted runs resume. Business actions run as the initiating user
via frappe.set_user so permission hooks fire naturally.
"""
from __future__ import annotations

import json
import time
import uuid

import frappe
from frappe.utils import now_datetime

from omnexa_eng_workflow_engine.engine import registry
from omnexa_eng_workflow_engine.engine import nodes_builtin  # noqa: F401 — registers builtins
from omnexa_eng_workflow_engine.engine.conditions import evaluate as eval_condition

MAX_NODES_PER_EXEC = 500
MAX_LOOP_ITERATIONS = 50


class ExecutionError(Exception):
	pass


def _next_nodes(edges, node_id, ctx):
	out = []
	for e in edges:
		if e.get("from") != node_id:
			continue
		cond = e.get("condition")
		if cond and not eval_condition(cond, ctx):
			continue
		out.append(e["to"])
	return out


def _node_row(execution, node_id, ntype):
	return frappe.get_doc({
		"doctype": "Omnexa Workflow Execution Node",
		"execution": execution, "node_id": node_id, "node_type": ntype,
		"status": "Running", "attempt": 1, "started_at": now_datetime(),
	})


def run_workflow(workflow_name, context=None, trigger_source="Manual",
                 input_data=None, sync=True, idempotency_key=None):
	"""Create + run an execution. Returns execution name."""
	wf = frappe.get_doc("Omnexa Workflow", workflow_name)
	if wf.status != "Published":
		frappe.throw(f"Workflow {workflow_name} is not Published (status={wf.status})")
	if wf.mode == "Documentation":
		frappe.throw("Documentation-mode workflows cannot be executed")
	definition = json.loads(wf.definition_json or "{}")
	nodes = {n["id"]: n for n in definition.get("nodes", [])}
	edges = definition.get("edges", [])
	start = next((n["id"] for n in definition.get("nodes", []) if n.get("type") == "start"), None)
	if not start:
		frappe.throw("Workflow has no start node")

	exec_name = f"WFE-{uuid.uuid4().hex[:10].upper()}"
	exec_doc = frappe.get_doc({
		"doctype": "Omnexa Workflow Execution",
		"execution_id": exec_name, "workflow": wf.name,
		"workflow_version": wf.version, "status": "Running",
		"trigger_source": trigger_source, "current_node": start,
		"company": (context or {}).get("company") or wf.company,
		"branch": (context or {}).get("branch") or wf.branch,
		"activity": (context or {}).get("activity") or wf.activity,
		"project": (context or {}).get("project") or wf.project,
		"initiated_by": frappe.session.user,
		"input_ref": json.dumps(input_data or {}, default=str)[:1000],
		"idempotency_key": idempotency_key,
		"started_at": now_datetime(),
	})
	exec_doc.insert(ignore_permissions=True)
	ctx = dict(context or {})
	ctx.update(input_data or {})
	ctx.update({"__input__": input_data or {}, "__workflow__": wf.name,
	            "__execution__": exec_doc.name, "__user__": frappe.session.user})
	try:
		_run_graph(exec_doc.name, nodes, edges, start, ctx)
	except _WaitForTask as w:
		exec_doc.db_set("status", "Waiting")
		exec_doc.db_set("current_node", w.node_id)
		frappe.db.commit()
		return exec_doc.name
	except Exception as e:
		exec_doc.db_set("status", "Failed")
		exec_doc.db_set("error", str(e)[:1000])
		exec_doc.db_set("completed_at", now_datetime())
		frappe.log_error(title=f"Workflow execution failed {exec_doc.name}", message=frappe.get_traceback())
		frappe.db.commit()
		if sync:
			raise
		return exec_doc.name

	exec_doc.db_set("status", "Completed")
	exec_doc.db_set("completed_at", now_datetime())
	st = frappe.utils.get_datetime(exec_doc.started_at)
	exec_doc.db_set("duration_ms", int((now_datetime() - st).total_seconds() * 1000))
	frappe.db.commit()
	return exec_doc.name


class _WaitForTask(Exception):
	def __init__(self, node_id):
		self.node_id = node_id


def _run_graph(exec_name, nodes, edges, start, ctx, visited=None):
	"""Walk the graph; supports sequential + conditional edges + loop counter."""
	visited = visited or {}
	queue = [start]
	steps = 0
	while queue:
		node_id = queue.pop(0)
		node = nodes.get(node_id)
		if not node:
			continue
		key = node["id"]
		visited[key] = visited.get(key, 0) + 1
		if visited[key] > MAX_LOOP_ITERATIONS:
			raise ExecutionError(f"Loop limit exceeded at node {key}")
		steps += 1
		if steps > MAX_NODES_PER_EXEC:
			raise ExecutionError("Node execution limit exceeded")

		ntype = node.get("type", "")
		if ntype == "end":
			return
		if ntype == "start":
			queue.extend(_next_nodes(edges, key, ctx))
			continue
		if ntype in ("decision", "condition"):
			cond = (node.get("config") or {}).get("condition")
			branch = "true" if (cond and eval_condition(cond, ctx)) else "false"
			for e in edges:
				if e.get("from") == key and (e.get("branch") in (None, branch) or e.get("label") == branch):
					queue.append(e["to"])
			if not any(e.get("from") == key for e in edges):
				queue.extend(_next_nodes(edges, key, ctx))
			continue

		# generic node execution
		row = _node_row(exec_name, key, ntype)
		row.insert(ignore_permissions=True)
		reg = registry.get(ntype)
		t0 = time.time()
		try:
			if reg is None:
				raise ExecutionError(f"Unknown node type: {ntype}")
			status, out = reg["handler"](node, ctx)
			row.db_set("status", "Completed" if status != "waiting" else "Waiting")
			row.db_set("output_json", json.dumps(out, default=str)[:4000])
			row.db_set("duration_ms", int((time.time() - t0) * 1000))
			row.db_set("completed_at", now_datetime())
			ctx[f"node_{key}"] = out
			if status == "waiting":
				row.db_set("status", "Waiting")
				row.save(ignore_permissions=True)
				frappe.db.commit()
				raise _WaitForTask(key)
			row.save(ignore_permissions=True)
			frappe.db.commit()
		except _WaitForTask:
			raise
		except Exception as e:
			row.db_set("status", "Failed")
			row.db_set("error", str(e)[:1000])
			row.db_set("completed_at", now_datetime())
			row.save(ignore_permissions=True)
			frappe.db.commit()
			raise
		queue.extend(_next_nodes(edges, key, ctx))
