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


@frappe.whitelist()
def decide_task(task_name: str, decision: str, comment: str = ""):
	"""Approve/Reject/Return a human task; resumes the waiting execution."""
	if decision not in ("Approve", "Reject", "Return"):
		frappe.throw("Invalid decision")
	task = frappe.get_doc("Omnexa Workflow Human Task", task_name)
	if task.status != "Pending":
		frappe.throw(f"Task already {task.status}")
	# permission: assignee user, member of assignee role, or System Manager
	ok = task.assignee == frappe.session.user or frappe.has_role(task.assignee) \
		if task.assignee_type == "Role" else task.assignee == frappe.session.user
	if not ok and not frappe.has_role("System Manager"):
		frappe.throw("Not authorized to decide this task", frappe.PermissionError)
	task.db_set({"status": {"Approve": "Approved", "Reject": "Rejected", "Return": "Returned"}[decision],
	             "decision": decision, "comment": comment,
	             "decided_by": frappe.session.user,
	             "decided_at": frappe.utils.now_datetime()})
	exec_name = task.execution
	if decision == "Approve":
		_resume_execution(exec_name)
	frappe.db.commit()
	return {"task": task.name, "status": task.status, "execution": exec_name}


def _resume_execution(exec_name: str):
	"""Resume a Waiting execution from the node after the completed human task."""
	from omnexa_eng_workflow_engine.engine.executor import _run_graph, _WaitForTask
	ex = frappe.get_doc("Omnexa Workflow Execution", exec_name)
	if ex.status != "Waiting":
		return
	wf = frappe.get_doc("Omnexa Workflow", ex.workflow)
	definition = json.loads(wf.definition_json or "{}")
	nodes = {n["id"]: n for n in definition.get("nodes", [])}
	edges = definition.get("edges", [])
	# rebuild ctx from recorded node outputs
	ctx = {"__workflow__": wf.name, "__execution__": exec_name, "__user__": ex.initiated_by}
	if ex.input_ref:
		try:
			ctx.update(json.loads(ex.input_ref))
		except Exception:
			pass
	for r in frappe.get_all("Omnexa Workflow Execution Node", filters={"execution": exec_name, "status": "Completed"},
	                        fields=["node_id", "output_json"]):
		try:
			ctx[f"node_{r.node_id}"] = json.loads(r.output_json or "{}")
		except Exception:
			pass
	# find edges out of the waiting node
	wait_node = ex.current_node
	nexts = [e["to"] for e in edges if e.get("from") == wait_node]
	ex.db_set("status", "Running")
	frappe.db.commit()
	from omnexa_eng_workflow_engine.engine.conditions import evaluate as _ev
	queue = []
	for e in edges:
		if e.get("from") != wait_node:
			continue
		cond = e.get("condition")
		if cond and not _ev(cond, ctx):
			continue
		queue.append(e["to"])
	if not queue:
		ex.db_set("status", "Completed")
		return
	# run remaining graph via BFS seeded at next nodes
	_run_graph_from(exec_name, nodes, edges, queue, ctx)


def _run_graph_from(exec_name, nodes, edges, queue, ctx):
	"""Continue execution from a set of next node ids (reuses executor loop)."""
	import omnexa_eng_workflow_engine.engine.executor as ex_mod
	orig_start = None
	# simplest: temporarily run _run_graph with synthetic start pointing at queue
	# -> implement inline BFS mirroring _run_graph but seeded
	from omnexa_eng_workflow_engine.engine.executor import _next_nodes, _node_row, _WaitForTask, ExecutionError, MAX_NODES_PER_EXEC, MAX_LOOP_ITERATIONS
	import time, json as _j
	from frappe.utils import now_datetime
	visited = {}
	steps = 0
	while queue:
		node_id = queue.pop(0)
		node = nodes.get(node_id)
		if not node:
			continue
		key = node["id"]
		visited[key] = visited.get(key, 0) + 1
		if visited[key] > MAX_LOOP_ITERATIONS:
			raise ExecutionError(f"Loop limit at {key}")
		steps += 1
		if steps > MAX_NODES_PER_EXEC:
			raise ExecutionError("Node limit")
		ntype = node.get("type", "")
		if ntype == "end":
			break
		if ntype in ("start",):
			queue.extend(_next_nodes(edges, key, ctx)); continue
		if ntype in ("decision", "condition"):
			from omnexa_eng_workflow_engine.engine.conditions import evaluate as _ev, eval_expression as _ee
			cond = (node.get("config") or {}).get("condition")
			branch = "true" if (cond and _ev(cond, ctx)) or (not cond and _ee((node.get("config") or {}).get("expr","False"), ctx)) else "false"
			for e in edges:
				if e.get("from") == key and e.get("label") in (None, branch):
					queue.append(e["to"])
			continue
		row = _node_row(exec_name, key, ntype)
		row.insert(ignore_permissions=True)
		reg = ex_mod.registry.get(ntype)
		t0 = time.time()
		try:
			if reg is None or reg.get("handler") is None:
				# control pseudo-nodes
				if ntype == "parallel_split":
					row.db_set("status","Completed"); row.save(ignore_permissions=True)
					queue.extend(_next_nodes(edges,key,ctx)); continue
				raise ExecutionError(f"Unknown/unhandled node: {ntype}")
			status, out = reg["handler"](node, ctx)
			row.db_set("status","Completed" if status!="waiting" else "Waiting")
			row.db_set("output_json",_j.dumps(out,default=str)[:4000])
			row.db_set("duration_ms",int((time.time()-t0)*1000)); row.db_set("completed_at",now_datetime())
			ctx[f"node_{key}"]=out
			row.save(ignore_permissions=True); frappe.db.commit()
			if status=="waiting":
				raise _WaitForTask(key)
			queue.extend(_next_nodes(edges,key,ctx))
		except _WaitForTask as w:
			exd=frappe.get_doc("Omnexa Workflow Execution",exec_name)
			exd.db_set("status","Waiting"); exd.db_set("current_node",w.node_id); frappe.db.commit()
			return
		except Exception as e:
			row.db_set("status","Failed"); row.db_set("error",str(e)[:1000]); row.db_set("completed_at",now_datetime())
			row.save(ignore_permissions=True); frappe.db.commit()
			exd=frappe.get_doc("Omnexa Workflow Execution",exec_name)
			exd.db_set("status","Failed"); exd.db_set("error",str(e)[:1000]); exd.db_set("completed_at",now_datetime())
			frappe.db.commit()
			raise
	exd=frappe.get_doc("Omnexa Workflow Execution",exec_name)
	exd.db_set("status","Completed"); exd.db_set("completed_at",now_datetime()); frappe.db.commit()


@frappe.whitelist()
def new_version(workflow: str, changelog: str = ""):
	"""Clone a workflow into a new Draft version."""
	if not frappe.has_permission("Omnexa Workflow", "write", workflow):
		frappe.throw("No permission", frappe.PermissionError)
	src = frappe.get_doc("Omnexa Workflow", workflow)
	maxv = frappe.db.get_value("Omnexa Workflow",
	                          {"workflow_code": src.workflow_code}, "max(version)") or 0
	doc = frappe.copy_doc(src)
	doc.name = None
	doc.version = maxv + 1
	doc.status = "Draft"
	doc.published_at = None
	doc.published_by = None
	doc.changelog = changelog
	doc.insert(ignore_permissions=True)
	frappe.db.commit()
	return doc.name


@frappe.whitelist()
def publish_version(workflow: str):
	"""Publish a draft version; retires other published versions of same code."""
	if not frappe.has_role("System Manager"):
		frappe.throw("Only System Manager can publish", frappe.PermissionError)
	doc = frappe.get_doc("Omnexa Workflow", workflow)
	if doc.status == "Published":
		return {"status": "already published"}
	doc.db_set({"status": "Published", "published_at": frappe.utils.now_datetime(),
	            "published_by": frappe.session.user})
	# retire siblings
	for sib in frappe.get_all("Omnexa Workflow",
	                          filters={"workflow_code": doc.workflow_code, "status": "Published", "name": ["!=", doc.name]},
	                          pluck="name"):
		frappe.db.set_value("Omnexa Workflow", sib, "status", "Retired")
	frappe.db.commit()
	return {"status": "Published", "version": doc.version}


@frappe.whitelist()
def list_versions(workflow_code: str):
	return frappe.get_all("Omnexa Workflow",
	                      filters={"workflow_code": workflow_code},
	                      fields=["name", "version", "status", "title", "published_at", "published_by", "changelog"],
	                      order_by="version desc")


@frappe.whitelist()
def execution_monitor(workflow: str | None = None, status: str | None = None, limit: int = 50):
	filters = {}
	if workflow: filters["workflow"] = workflow
	if status: filters["status"] = status
	return frappe.get_all("Omnexa Workflow Execution", filters=filters,
	                      fields=["name", "execution_id", "workflow", "workflow_version", "status",
	                              "trigger_source", "current_node", "initiated_by", "started_at",
	                              "completed_at", "duration_ms", "error"],
	                      order_by="creation desc", limit_page_length=limit)


@frappe.whitelist()
def execution_detail(execution: str):
	ex = frappe.get_doc("Omnexa Workflow Execution", execution)
	nodes = frappe.get_all("Omnexa Workflow Execution Node", filters={"execution": execution},
	                      fields=["node_id", "node_type", "status", "attempt", "input_json",
	                              "output_json", "error", "duration_ms", "started_at", "completed_at"],
	                      order_by="creation asc")
	tasks = frappe.get_all("Omnexa Workflow Human Task", filters={"execution": execution},
	                      fields=["name", "node_id", "task_type", "assignee", "status", "decision", "decided_by", "decided_at"])
	return {"execution": ex.as_dict(), "nodes": nodes, "tasks": tasks}
