# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt
"""Trigger engine — document events, schedules, manual, business events.

Document triggers fire via doc_events hooks -> dispatch(). Dedupe by
(trigger, doctype, docname, event) within a short window using cache.
"""
from __future__ import annotations

import frappe

from omnexa_eng_workflow_engine.engine.executor import run_workflow

_DOC_EVENT_MAP = {
	"after_insert": "on_update", "on_update": "on_update",
	"on_submit": "on_submit", "on_cancel": "on_cancel",
	"on_update_after_submit": "on_update_after_submit", "on_trash": "on_trash",
}


def _any_triggers():
	v = frappe.cache().get_value("omnexa_wf_has_triggers")
	if v is None:
		v = int(frappe.db.count("Omnexa Workflow Trigger", {"enabled": 1}) > 0)
		frappe.cache().set_value("omnexa_wf_has_triggers", v, expires_in_sec=300)
	return bool(v)


def _enabled_triggers(doctype=None, event=None):
	if not _any_triggers():
		return []
	filters = {"trigger_type": ["in", ["Document", "Event"]], "enabled": 1}
	if doctype:
		filters["document_type"] = doctype
	rows = frappe.get_all("Omnexa Workflow Trigger", filters=filters,
	                      fields=["name", "workflow", "trigger_type", "document_type",
	                              "document_event", "event_key", "config_json"])
	out = []
	for r in rows:
		if r.trigger_type == "Event":
			if event and r.event_key == event:
				out.append(r)
		elif r.document_event == event or (event == "after_insert" and r.document_event == "on_update"):
			out.append(r)
	return out


def dispatch(doc, method=None):
	"""doc_events handler — signature (doc, method). Never raises."""
	try:
		doctype, name, event = doc.doctype, doc.name, (method or "")
		mapped = _DOC_EVENT_MAP.get(event, event)
		for t in _enabled_triggers(doctype, mapped):
			key = f"wftrig:{t.name}:{doctype}:{name}:{mapped}"
			# DB-level dedupe — frappe.cache get_value negative-caches misses
			# in frappe.local.cache within a request, defeating set_value dedupe.
			if frappe.db.exists("Omnexa Workflow Execution", {"idempotency_key": key}):
				continue
			try:
				wf = frappe.get_doc("Omnexa Workflow", t.workflow)
				if wf.status != "Published" or wf.mode != "Executable":
					continue
				ctx = {}
				for f in ("company", "branch", "activity", "project"):
					v = getattr(doc, f, None)
					if not v and frappe.get_meta(doctype).has_field(f):
						v = frappe.db.get_value(doctype, name, f)
					ctx[f] = v
				run_workflow(t.workflow, context=ctx, trigger_source="Document",
				            input_data={"doctype": doctype, "name": name, "event": mapped},
				            sync=False, idempotency_key=key)
			except Exception:
				frappe.log_error(title=f"Workflow trigger failed {t.name}", message=frappe.get_traceback())
	except Exception:
		frappe.log_error(title="Workflow trigger dispatch", message=frappe.get_traceback())


def fire_business_event(event_key, context=None, input_data=None):
	"""API for modules to emit business events (payment received, stock low...)."""
	for t in _enabled_triggers(event=event_key):
		key = f"wftrig:{t.name}:{event_key}:{frappe.generate_hash(length=8)}"
		try:
			run_workflow(t.workflow, context=context or {}, trigger_source="Event",
			            input_data=input_data, sync=False, idempotency_key=key)
		except Exception:
			frappe.log_error(title=f"Workflow event trigger failed {t.name}", message=frappe.get_traceback())


def run_scheduled():
	"""scheduler_events hook — scan enabled Schedule triggers."""
	for t in frappe.get_all("Omnexa Workflow Trigger",
	                        filters={"trigger_type": "Schedule", "enabled": 1},
	                        fields=["name", "workflow", "schedule", "config_json"]):
		# simple schedules: hourly/daily/weekly/monthly
		sched = (t.schedule or "").lower()
		key = f"wfsched:{t.name}:{frappe.utils.today()}"
		if frappe.cache().get_value(key):
			continue
		import json as _j
		cfg = _j.loads(t.config_json or "{}")
		frappe.cache().set_value(key, 1, expires_in_sec=86400)
		try:
			run_workflow(t.workflow, context=cfg.get("context") or {},
			            trigger_source="Schedule", input_data=cfg.get("input"), sync=False)
		except Exception:
			frappe.log_error(title=f"Workflow schedule failed {t.name}", message=frappe.get_traceback())
