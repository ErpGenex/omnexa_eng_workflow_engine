# Copyright (c) 2026, Omnexa and contributors
# License: MIT. See license.txt

"""Activity Template engine — domain merge, compare, import/export (§19.5).

JSON domains deep-merge over the inheritance chain; local keys always win
and are never overwritten by later global template changes.
"""

from __future__ import annotations

import json

import frappe
from frappe import _

JSON_DOMAINS = (
	"account_mappings",
	"inventory_settings",
	"project_settings",
	"approval_rules",
	"kpis",
	"reports",
	"integrations",
	"localization_settings",
)

TEXT_LIST_FIELDS = ("required_doctypes", "roles")

SCALAR_FIELDS = ("sector", "activity", "company", "workflow_template")


def _parse_json_field(value):
	if not value:
		return {}
	if isinstance(value, str):
		try:
			return json.loads(value)
		except ValueError:
			return {"__invalid__": value}
	return value


def _deep_merge(base: dict, override: dict) -> dict:
	"""Recursive dict merge — override wins; lists replace wholesale."""
	out = dict(base)
	for k, v in (override or {}).items():
		if isinstance(v, dict) and isinstance(out.get(k), dict):
			out[k] = _deep_merge(out[k], v)
		else:
			out[k] = v
	return out


def _chain(name: str, _seen: set | None = None) -> list[str]:
	_seen = _seen or set()
	chain = []
	cur = name
	while cur and cur not in _seen:
		_seen.add(cur)
		chain.append(cur)
		cur = frappe.db.get_value("Activity Template", cur, "inherits_from")
	return chain


def effective_template(name: str) -> dict:
	"""Merged effective template: root ancestor first, self last.

	Returns {domain: merged_value} for all JSON domains + scalars + text lists.
	"""
	chain = _chain(name)
	chain.reverse()
	eff = {d: {} for d in JSON_DOMAINS}
	scalars = {f: None for f in SCALAR_FIELDS}
	texts = {f: "" for f in TEXT_LIST_FIELDS}

	for tmpl in chain:
		row = frappe.db.get_value(
			"Activity Template", tmpl,
			["sector", "activity", "company", "workflow_template",
			 "required_doctypes", "roles"] + list(JSON_DOMAINS),
			as_dict=True,
		)
		if not row:
			continue
		for f in SCALAR_FIELDS:
			if row.get(f):
				scalars[f] = row[f]
		for f in TEXT_LIST_FIELDS:
			if row.get(f):
				texts[f] = row[f]
		for d in JSON_DOMAINS:
			parsed = _parse_json_field(row.get(d))
			if "__invalid__" in parsed:
				continue
			if parsed:
				eff[d] = _deep_merge(eff[d], parsed) if eff[d] else parsed

	return {"domains": eff, "scalars": scalars, "texts": texts, "chain": chain}


def compare_templates(name_a: str, name_b: str) -> dict:
	"""Diff two templates' effective graphs — for version compare UI."""
	a = effective_template(name_a)
	b = effective_template(name_b)
	diff = {"only_in_a": [], "only_in_b": [], "changed": {}}
	for d in JSON_DOMAINS:
		av, bv = a["domains"].get(d) or {}, b["domains"].get(d) or {}
		if av == bv:
			continue
		ka, kb = set(_flatten(av)), set(_flatten(bv))
		for k in sorted(ka - kb):
			diff["only_in_a"].append(f"{d}.{k}")
		for k in sorted(kb - ka):
			diff["only_in_b"].append(f"{d}.{k}")
		for k in sorted(ka & kb):
			if _get_path(av, k) != _get_path(bv, k):
				diff["changed"][f"{d}.{k}"] = {"a": _get_path(av, k), "b": _get_path(bv, k)}
	for f in SCALAR_FIELDS + TEXT_LIST_FIELDS:
		av = a["scalars"].get(f) if f in SCALAR_FIELDS else a["texts"].get(f)
		bv = b["scalars"].get(f) if f in SCALAR_FIELDS else b["texts"].get(f)
		if av != bv:
			diff["changed"][f] = {"a": av, "b": bv}
	return diff


def _flatten(obj, prefix=""):
	if isinstance(obj, dict):
		for k, v in obj.items():
			yield from _flatten(v, f"{prefix}.{k}" if prefix else str(k))
	else:
		yield prefix


def _get_path(obj, path):
	cur = obj
	for part in path.split("."):
		if not isinstance(cur, dict) or part not in cur:
			return None
		cur = cur[part]
	return cur


def export_template(name: str) -> dict:
	"""Serializable export payload (no name/owner/timestamps)."""
	doc = frappe.get_doc("Activity Template", name)
	data = doc.as_dict()
	for k in ("name", "creation", "modified", "modified_by", "owner", "docstatus", "idx"):
		data.pop(k, None)
	return data


def import_template(payload: dict, user: str | None = None) -> str:
	"""Create a Draft template from an export payload. Returns new name."""
	data = dict(payload)
	for k in ("name", "creation", "modified", "modified_by", "owner", "docstatus", "idx",
			  "status", "published_at", "published_workflow", "__islocal"):
		data.pop(k, None)
	data["status"] = "Draft"
	data["__islocal"] = 1
	# (template_code, version) is unique — an import of an existing code
	# becomes the next draft version rather than colliding.
	code = data.get("template_code")
	if code and frappe.db.exists("Activity Template", {"template_code": code}):
		max_version = frappe.db.sql(
			"SELECT COALESCE(MAX(version), 0) FROM `tabActivity Template` WHERE template_code = %s",
			(code,),
		)[0][0]
		data["version"] = max_version + 1
	doc = frappe.get_doc(data)
	doc.insert()
	return doc.name
