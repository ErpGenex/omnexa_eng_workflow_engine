# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt
"""Node Registry — code-first registry, extendable via hooks.

Each node type: {key, category, label, icon, config_schema(list of {field,fieldtype,label,reqd,options}),
handler(node, ctx) -> (status, output_dict)}
Apps register extra business nodes via hooks `omnexa_workflow_node_actions`.
"""
from __future__ import annotations

import frappe

NODES: dict[str, dict] = {}


def register(key, category, label, handler, config_schema=None, icon=None, outputs=None):
	NODES[key] = {"key": key, "category": category, "label": label, "icon": icon,
	              "config_schema": config_schema or [], "handler": handler,
	              "outputs": outputs or ["success", "output"]}


def all_nodes() -> dict:
	_load_app_nodes()
	return NODES


def get(key):
	_load_app_nodes()
	return NODES.get(key)


# built-in node types (control flow handled by executor; registered for catalog/validation)
for _k, _c, _l in [("start","Control","Start"),("end","Control","End"),
                   ("decision","Control","Decision"),("switch","Control","Switch"),
                   ("parallel_split","Control","Parallel Split"),("parallel_join","Control","Parallel Join"),
                   ("loop","Control","Loop"),("wait","Control","Wait"),("stop_node","Control","Terminate")]:
	NODES[_k]={"key":_k,"category":_c,"label":_l,"icon":None,"config_schema":[],"handler":None,"outputs":["success"]}

_loaded = False
def _load_app_nodes():
	global _loaded
	if _loaded:
		return
	_loaded = True
	for hook in frappe.get_hooks("omnexa_workflow_node_actions") or []:
		try:
			mod = frappe.get_attr(hook)
			if callable(mod):
				mod(register)
			elif isinstance(mod, dict):
				for k, v in mod.items():
					NODES[k] = v
		except Exception:
			frappe.log_error(title="workflow node registry", message=frappe.get_traceback())
