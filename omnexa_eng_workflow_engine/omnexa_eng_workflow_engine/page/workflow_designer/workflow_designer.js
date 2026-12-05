frappe.pages["workflow-designer"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Workflow Designer"),
		single_column: true,
	});

	const WT_API = "omnexa_eng_workflow_engine.omnexa_eng_workflow_engine.doctype.workflow_template.workflow_template";
	const ENG_API = "omnexa_eng_workflow_engine.workflow_template_engine";

	let templates = [];
	let current = null; // {name, status, doc_type, state_field, graph}
	let selected = null; // {kind:'state'|'transition', index}

	const $body = $(
		`<div class="workflow-designer">
			<div class="d-flex mb-3" style="gap:8px;align-items:center;flex-wrap:wrap">
				<div style="min-width:280px" data-field="template"></div>
				<button class="btn btn-default" data-action="new-version">${__("New Version")}</button>
				<button class="btn btn-primary" data-action="save">${__("Save Graph")}</button>
				<button class="btn btn-default" data-action="preview">${__("Preview Effective")}</button>
				<span class="text-muted" data-field="status"></span>
			</div>
			<div class="alert alert-warning py-2 small" data-field="readonly-hint" style="display:none">
				${__("Published templates are immutable — create a new version to edit.")}
			</div>
			<div class="row">
				<div class="col-md-8">
					<div class="d-flex mb-2" style="gap:8px">
						<button class="btn btn-sm btn-default" data-action="add-state">${__("+ State")}</button>
						<button class="btn btn-sm btn-default" data-action="add-transition">${__("+ Transition")}</button>
					</div>
					<div data-field="canvas" style="position:relative;background:#fafafa;border:1px solid #e5e7eb;border-radius:8px;min-height:320px;padding:16px"></div>
				</div>
				<div class="col-md-4">
					<div class="card"><div class="card-body" data-field="editor">
						<p class="text-muted mb-0">${__("Select a state or transition to edit.")}</p>
					</div></div>
				</div>
			</div>
		</div>`
	);
	$(page.body).append($body);

	const esc = frappe.utils.escape_html;

	function parseGraph(raw) {
		if (!raw) return { states: [], transitions: [] };
		if (typeof raw === "string") {
			try { return JSON.parse(raw); } catch (e) { return { states: [], transitions: [] }; }
		}
		return {
			states: raw.states || [],
			transitions: raw.transitions || [],
			remove_states: raw.remove_states || [],
			remove_transitions: raw.remove_transitions || [],
		};
	}

	function loadTemplates() {
		frappe.call({
			method: "frappe.client.get_list",
			args: {
				doctype: "Workflow Template",
				fields: ["name", "template_code", "version", "status", "applies_to_doctype"],
				order_by: "template_code, version",
				limit_page_length: 200,
			},
			callback: (r) => {
				templates = r.message || [];
				const $sel = $body.find('[data-field="template"]');
				$sel.empty();
				$sel.append(`<select class="form-control" style="width:100%">
					<option value="">${__("Select template…")}</option></select>`);
				const $select = $sel.find("select");
				templates.forEach((t, i) => {
					$select.append(`<option value="${i}">${esc(t.template_code)} v${t.version} — ${esc(t.applies_to_doctype)} [${esc(t.status)}]</option>`);
				});
				$select.on("change", () => {
					const t = templates[$select.val()];
					if (t) loadTemplate(t.name);
				});
			},
		});
	}

	function loadTemplate(name) {
		frappe.call({
			method: "frappe.client.get",
			args: { doctype: "Workflow Template", name },
			callback: (r) => {
				const d = r.message;
				current = {
					name: d.name,
					status: d.status,
					doc_type: d.applies_to_doctype,
					state_field: d.workflow_state_field || "workflow_state",
					graph: parseGraph(d.graph_json),
				};
				selected = null;
				renderStatus();
				renderCanvas();
				renderEditor();
			},
		});
	}

	function renderStatus() {
		const $s = $body.find('[data-field="status"]');
		const $h = $body.find('[data-field="readonly-hint"]');
		if (!current) { $s.text(__("No template selected")); $h.hide(); return; }
		$s.text(`${current.doc_type} · ${current.state_field} · ${current.status}`);
		const ro = current.status !== "Draft";
		$h.toggle(ro);
		$body.find('[data-action="save"],[data-action="add-state"],[data-action="add-transition"]').prop("disabled", ro);
	}

	function stateIndex(stateName) {
		return current.graph.states.findIndex((s) => s.state === stateName);
	}

	function renderCanvas() {
		const $c = $body.find('[data-field="canvas"]').empty();
		if (!current) return;
		const states = current.graph.states;
		const trans = current.graph.transitions;
		if (!states.length) {
			$c.html(`<p class="text-muted text-center py-5">${__("No states yet — add one to start.")}</p>`);
			return;
		}
		const colW = 180, boxH = 64, gapX = 60, top = 90;
		const width = Math.max(states.length * (colW + gapX), 600);
		$c.css("min-height", top + boxH + 120 + "px");

		// SVG arrows layer
		const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
		svg.setAttribute("width", width); svg.setAttribute("height", "100%");
		svg.style.cssText = "position:absolute;left:16px;top:0;pointer-events:none";

		const pos = {};
		states.forEach((s, i) => { pos[s.state] = { x: i * (colW + gapX) + 10, y: top, w: colW, h: boxH }; });

		trans.forEach((t, ti) => {
			const a = pos[t.state], b = pos[t.next_state];
			if (!a || !b) return;
			const x1 = a.x + a.w, y1 = a.y + a.h / 2;
			const x2 = b.x, y2 = b.y + b.h / 2;
			const my = (y1 + y2) / 2 - 24;
			const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
			path.setAttribute("d", `M ${x1} ${y1} C ${x1 + 40} ${my}, ${x2 - 40} ${my}, ${x2} ${y2}`);
			path.setAttribute("fill", "none");
			path.setAttribute("stroke", "#94a3b8");
			path.setAttribute("stroke-width", "1.5");
			path.style.pointerEvents = "stroke";
			path.style.cursor = "pointer";
			path.onclick = () => { selected = { kind: "transition", index: ti }; renderEditor(); highlight(); };
			// arrow head
			const head = document.createElementNS("http://www.w3.org/2000/svg", "path");
			head.setAttribute("d", `M ${x2} ${y2} l -8 -4 v 8 z`);
			head.setAttribute("fill", "#94a3b8");
			svg.appendChild(path); svg.appendChild(head);
			// action label
			const txt = document.createElementNS("http://www.w3.org/2000/svg", "text");
			txt.setAttribute("x", (x1 + x2) / 2); txt.setAttribute("y", my + 8);
			txt.setAttribute("text-anchor", "middle"); txt.setAttribute("font-size", "11");
			txt.setAttribute("fill", "#475569");
			txt.textContent = t.action || "→";
			svg.appendChild(txt);
		});
		$c.append(svg);

		states.forEach((s, i) => {
			const p = pos[s.state];
			const $n = $(`<div class="text-center" style="position:absolute;left:${p.x}px;top:${p.y}px;width:${p.w}px">
				<div class="btn btn-outline-primary rounded state-node" data-i="${i}" style="width:100%;white-space:normal">
					<div class="fw-bold">${esc(s.state)}</div>
					<div class="small text-muted">doc_status: ${esc(s.doc_status ?? "0")}</div>
				</div></div>`);
			$n.find(".state-node").on("click", () => { selected = { kind: "state", index: i }; renderEditor(); highlight(); });
			$c.append($n);
		});
		highlight();
	}

	function highlight() {
		$body.find(".state-node").removeClass("btn-primary").addClass("btn-outline-primary");
		if (selected && selected.kind === "state") {
			$body.find(`.state-node[data-i="${selected.index}"]`).removeClass("btn-outline-primary").addClass("btn-primary");
		}
	}

	function field(label, name, value, type = "text", options) {
		if (type === "select") {
			const opts = (options || []).map((o) => `<option value="${esc(o[0])}" ${String(o[0]) === String(value) ? "selected" : ""}>${esc(o[1])}</option>`).join("");
			return `<div class="mb-2"><label class="small">${esc(label)}</label><select class="form-control" data-f="${name}">${opts}</select></div>`;
		}
		return `<div class="mb-2"><label class="small">${esc(label)}</label><input class="form-control" data-f="${name}" value="${esc(value ?? "")}" ${type === "number" ? 'type="number" step="0.01"' : ""}></div>`;
	}

	const DOC_STATUS = [["0", "Draft (0)"], ["1", "Submitted (1)"], ["2", "Cancelled (2)"]];
	const YESNO = [[0, "No"], [1, "Yes"]];

	function renderEditor() {
		const $e = $body.find('[data-field="editor"]');
		if (!current) { $e.html(`<p class="text-muted mb-0">${__("Select a template first.")}</p>`); return; }
		if (!selected) { $e.html(`<p class="text-muted mb-0">${__("Select a state or transition to edit.")}</p>`); return; }
		if (selected.kind === "state") {
			const s = current.graph.states[selected.index];
			$e.html(`
				<div class="d-flex justify-content-between mb-2"><b>${__("State")}</b>
				<button class="btn btn-xs btn-danger" data-action="del-state">${__("Delete")}</button></div>
				${field("State name", "state", s.state)}
				${field("Document Status", "doc_status", s.doc_status ?? "0", "select", DOC_STATUS)}
				${field("Allow Edit (role)", "allow_edit", s.allow_edit)}
				${field("Is Optional", "is_optional_state", s.is_optional_state ?? 0, "select", YESNO)}
				${field("Avoid Status Override", "avoid_status_override", s.avoid_status_override ?? 0, "select", YESNO)}
				${field("Message", "message", s.message)}`);
		} else {
			const t = current.graph.transitions[selected.index];
			const stateOpts = current.graph.states.map((s) => [s.state, s.state]);
			$e.html(`
				<div class="d-flex justify-content-between mb-2"><b>${__("Transition")}</b>
				<button class="btn btn-xs btn-danger" data-action="del-transition">${__("Delete")}</button></div>
				${field("From State", "state", t.state, "select", stateOpts)}
				${field("Action", "action", t.action)}
				${field("Next State", "next_state", t.next_state, "select", stateOpts)}
				${field("Allowed (role)", "allowed", t.allowed)}
				${field("Allow Self Approval", "allow_self_approval", t.allow_self_approval ?? 0, "select", YESNO)}
				${field("Condition", "condition", t.condition)}`);
		}
		$e.find("[data-f]").on("input change", (ev) => {
			const f = ev.target.dataset.f;
			let v = ev.target.value;
			if (["doc_status", "is_optional_state", "avoid_status_override", "allow_self_approval"].includes(f)) v = parseInt(v, 10);
			if (selected.kind === "state") current.graph.states[selected.index][f] = v;
			else current.graph.transitions[selected.index][f] = v;
		});
		$e.find('[data-action="del-state"]').on("click", () => {
			frappe.confirm(__("Delete this state?"), () => {
				current.graph.states.splice(selected.index, 1);
				selected = null; renderCanvas(); renderEditor();
			});
		});
		$e.find('[data-action="del-transition"]').on("click", () => {
			frappe.confirm(__("Delete this transition?"), () => {
				current.graph.transitions.splice(selected.index, 1);
				selected = null; renderCanvas(); renderEditor();
			});
		});
	}

	$body.on("click", '[data-action="add-state"]', () => {
		if (!current || current.status !== "Draft") return;
		const name = frappe.prompt({ fieldtype: "Data", label: __("State name"), fieldname: "state", reqd: 1 }, (vals) => {
			current.graph.states.push({ state: vals.state, doc_status: "0", allow_edit: "", is_optional_state: 0, avoid_status_override: 0, message: "" });
			selected = { kind: "state", index: current.graph.states.length - 1 };
			renderCanvas(); renderEditor();
		});
	});
	$body.on("click", '[data-action="add-transition"]', () => {
		if (!current || current.status !== "Draft") return;
		if (!current.graph.states.length) { frappe.msgprint(__("Add a state first.")); return; }
		const s0 = current.graph.states[0].state;
		current.graph.transitions.push({ state: s0, action: __("Submit"), next_state: s0, allowed: "", allow_self_approval: 0, condition: "" });
		selected = { kind: "transition", index: current.graph.transitions.length - 1 };
		renderCanvas(); renderEditor();
	});
	$body.on("click", '[data-action="save"]', () => {
		if (!current) return;
		const payload = {
			states: current.graph.states,
			transitions: current.graph.transitions,
			remove_states: current.graph.remove_states || [],
			remove_transitions: current.graph.remove_transitions || [],
		};
		frappe.call({
			method: WT_API + ".save_workflow_template_graph",
			args: { name: current.name, graph_json: JSON.stringify(payload) },
			callback: (r) => {
				if (!r.exc) { frappe.show_alert({ message: __("Graph saved"), indicator: "green" }); loadTemplate(current.name); }
			},
		});
	});
	$body.on("click", '[data-action="preview"]', () => {
		if (!current) return;
		frappe.call({
			method: WT_API + ".preview_effective_graph",
			args: { name: current.name },
			callback: (r) => {
				const g = r.message || {};
				frappe.msgprint({
					title: __("Effective graph (inherited)"),
					message: `<pre style="max-height:400px;overflow:auto">${esc(JSON.stringify(g, null, 2))}</pre>`,
					wide: true,
				});
			},
		});
	});
	$body.on("click", '[data-action="new-version"]', () => {
		if (!current) return;
		frappe.call({
			method: WT_API + ".new_workflow_template_version",
			args: { name: current.name },
			callback: (r) => {
				if (r.message) { frappe.show_alert({ message: __("New draft version created"), indicator: "green" }); loadTemplates(); }
			},
		});
	});

	loadTemplates();
};
