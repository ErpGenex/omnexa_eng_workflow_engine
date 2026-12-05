# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt

"""Workflow Template engine — graph inheritance merge + publish to Frappe Workflow.

Graph JSON schema::

    {
      "workflow_state_field": "workflow_state",
      "send_email_alert": 0,
      "override_status": 0,
      "states": [{"state": "Draft", "doc_status": "0", "allow_edit": "Role",
                  "is_optional_state": 0, "avoid_status_override": 0, "message": ""}],
      "transitions": [{"state": "Draft", "action": "Submit",
                       "next_state": "Pending", "allowed": "Role",
                       "allow_self_approval": 0, "condition": ""}],
      "remove_states": ["Old State"],
      "remove_transitions": [{"state": "Draft", "action": "Submit"}]
    }

Inheritance: ``inherits_from`` chain (Published parents only, same DocType).
Effective graph = root parent merged downward; child entries override by key,
``remove_*`` lists delete inherited entries.
"""

from __future__ import annotations

import json

import frappe
from frappe import _
from frappe.utils import now_datetime

SCOPE_LINK_FIELDS = {
	"Activity": "activity",
	"Company": "company",
	"Branch": "branch",
	"Project": "project",
}

_STATE_KEYS = ("state", "doc_status", "allow_edit", "is_optional_state",
               "avoid_status_override", "message")
_TRANSITION_KEYS = ("state", "action", "next_state", "allowed",
                    "allow_self_approval", "condition")


def parse_graph(raw) -> dict:
	"""Parse graph_json (dict or JSON string) into normalized graph."""
	if not raw:
		return {"states": [], "transitions": []}
	if isinstance(raw, str):
		raw = json.loads(raw)
	graph = {
		"states": list(raw.get("states") or []),
		"transitions": list(raw.get("transitions") or []),
		"remove_states": list(raw.get("remove_states") or []),
		"remove_transitions": list(raw.get("remove_transitions") or []),
	}
	return graph


def _state_key(s: dict) -> str:
	return str(s.get("state") or "").strip()


def _transition_key(t: dict) -> tuple:
	return (
		str(t.get("state") or "").strip(),
		str(t.get("action") or "").strip(),
		str(t.get("next_state") or "").strip(),
	)


def merge_graphs(parent: dict, child: dict) -> dict:
	"""Merge child graph over parent graph. Child wins on key collision."""
	states = {_state_key(s): dict(s) for s in parent.get("states", []) if _state_key(s)}
	for s in child.get("states", []):
		k = _state_key(s)
		if k:
			states[k] = {**states.get(k, {}), **{kk: vv for kk, vv in s.items() if kk in _STATE_KEYS or kk == "state"}}
	for name in child.get("remove_states", []):
		states.pop(str(name).strip(), None)

	transitions = {_transition_key(t): dict(t) for t in parent.get("transitions", []) if _transition_key(t)[0]}
	for t in child.get("transitions", []):
		k = _transition_key(t)
		if k[0]:
			transitions[k] = {**transitions.get(k, {}), **{kk: vv for kk, vv in t.items() if kk in _TRANSITION_KEYS or kk in ("state", "action", "next_state")}}
	for rt in child.get("remove_transitions", []):
		# removal matches on (state, action) prefix — next_state wildcard
		for k in [k for k in transitions if k[0] == str(rt.get("state") or "").strip()
				  and k[1] == str(rt.get("action") or "").strip()]:
			transitions.pop(k, None)

	return {
		"states": list(states.values()),
		"transitions": list(transitions.values()),
	}


def inheritance_chain(template_name: str, _seen: set | None = None) -> list[str]:
	"""Return [self, parent, grandparent, ...] names, cycle-safe."""
	_seen = _seen or set()
	chain = []
	cur = template_name
	while cur and cur not in _seen:
		_seen.add(cur)
		chain.append(cur)
		cur = frappe.db.get_value("Workflow Template", cur, "inherits_from")
	return chain


def effective_graph(template_name: str) -> dict:
	"""Merged graph for a template: oldest ancestor first, self last."""
	chain = inheritance_chain(template_name)
	chain.reverse()  # root ancestor → self
	merged: dict = {"states": [], "transitions": []}
	for name in chain:
		raw = frappe.db.get_value("Workflow Template", name, "graph_json")
		merged = merge_graphs(merged, parse_graph(raw))
	return merged


def validate_graph(graph: dict, doctype: str | None = None) -> None:
	"""Structural validation of an effective graph."""
	states = {_state_key(s) for s in graph.get("states", []) if _state_key(s)}
	transitions = graph.get("transitions", [])
	if not states:
		frappe.throw(_("Workflow Template graph must define at least one state."), title=_("Graph"))
	if not transitions:
		frappe.throw(_("Workflow Template graph must define at least one transition."), title=_("Graph"))
	state_names = {str(t.get("state") or "").strip() for t in transitions}
	state_names |= {str(t.get("next_state") or "").strip() for t in transitions}
	state_names.discard("")
	unknown = state_names - states
	if unknown:
		frappe.throw(
			_("Transitions reference undefined states: {0}").format(", ".join(sorted(unknown))),
			title=_("Graph"),
		)
	if doctype and not frappe.db.exists("DocType", doctype):
		frappe.throw(_("Document Type {0} does not exist.").format(doctype), title=_("DocType"))


def _ensure_state(state_name: str) -> None:
	if not frappe.db.exists("Workflow State", state_name):
		frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": state_name}).insert(
			ignore_permissions=True
		)


def _ensure_action(action_name: str) -> None:
	if not frappe.db.exists("Workflow Action Master", action_name):
		frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": action_name}).insert(
			ignore_permissions=True
		)


def publish_template(doc) -> str:
	"""Materialize the template's effective graph into a Frappe Workflow doc.

	Returns the Workflow name. Idempotent: republishing updates the same
	Workflow document linked on the template.
	"""
	graph = effective_graph(doc.name)
	validate_graph(graph, doc.applies_to_doctype)

	for s in graph["states"]:
		_ensure_state(_state_key(s))
	for t in graph["transitions"]:
		_ensure_action(str(t.get("action") or "").strip() or "Update")

	workflow_name = doc.published_workflow or f"WT-{doc.name}"
	# Frappe allows one ACTIVE workflow per DocType — resolve conflicts.
	others = frappe.get_all(
		"Workflow",
		filters={"document_type": doc.applies_to_doctype, "is_active": 1},
		pluck="name",
	)
	others = [n for n in others if n != workflow_name]
	if others and not doc.replace_existing:
		frappe.throw(
			_("An active Workflow already exists for {0}: {1}. Enable 'Replace Existing' or deactivate it first.").format(
				doc.applies_to_doctype, ", ".join(others)
			),
			title=_("Workflow Conflict"),
		)
	for n in others:
		old = frappe.get_doc("Workflow", n)
		old.is_active = 0
		old.save(ignore_permissions=True)

	_DEFAULT_ROLE = "System Manager"
	_DEFAULT_ACTION = "Update"

	states = [
		{
			"state": _state_key(s),
			"doc_status": str(s.get("doc_status") or "0"),
			"allow_edit": s.get("allow_edit") or _DEFAULT_ROLE,
			"is_optional_state": 1 if s.get("is_optional_state") else 0,
			"avoid_status_override": 1 if s.get("avoid_status_override") else 0,
			"message": s.get("message") or None,
		}
		for s in graph["states"]
		if _state_key(s)
	]
	transitions = [
		{
			"state": str(t.get("state") or "").strip(),
			"action": str(t.get("action") or "").strip() or _DEFAULT_ACTION,
			"next_state": str(t.get("next_state") or "").strip(),
			"allowed": t.get("allowed") or _DEFAULT_ROLE,
			"allow_self_approval": 1 if t.get("allow_self_approval") else 0,
			"condition": t.get("condition") or None,
		}
		for t in graph["transitions"]
		if str(t.get("state") or "").strip() and str(t.get("next_state") or "").strip()
	]

	if frappe.db.exists("Workflow", workflow_name):
		wf = frappe.get_doc("Workflow", workflow_name)
	else:
		wf = frappe.new_doc("Workflow")
		wf.workflow_name = workflow_name
	wf.update(
		{
			"document_type": doc.applies_to_doctype,
			"workflow_state_field": doc.workflow_state_field or "workflow_state",
			"is_active": 1,
			"override_status": 1 if doc.override_status else 0,
			"send_email_alert": 1 if doc.send_email_alert else 0,
			"states": states,
			"transitions": transitions,
		}
	)
	wf.save(ignore_permissions=True)
	return wf.name


def retire_template(doc) -> None:
	"""Deactivate the published Frappe Workflow (template stays Retired)."""
	if doc.published_workflow and frappe.db.exists("Workflow", doc.published_workflow):
		wf = frappe.get_doc("Workflow", doc.published_workflow)
		if wf.is_active:
			wf.is_active = 0
			wf.save(ignore_permissions=True)
