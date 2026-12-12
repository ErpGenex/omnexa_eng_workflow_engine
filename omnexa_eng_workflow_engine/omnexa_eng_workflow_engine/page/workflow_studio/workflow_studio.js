// Workflow Studio — visual designer for Omnexa Workflow definitions.
// Vanilla JS + SVG canvas (no build deps). Nodes dragged from palette,
// edges drawn by click source -> click target. Saves definition_json.
frappe.pages["workflow-studio"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper, title: __("Workflow Studio"), single_column: true,
	});
	const API = "omnexa_eng_workflow_engine.engine.api";
	let wf = null;          // {name, definition}
	let nodes = [], edges = [], selected = null, linkFrom = null;
	let catalog = [];

	page.main.html(`
	<div class="workflow-studio" style="display:flex;gap:8px;height:calc(100vh - 120px)">
		<div style="width:220px;border:1px solid var(--border-color);border-radius:8px;padding:8px;overflow:auto">
			<input id="ws-search" class="form-control input-sm mb-2" placeholder="${__('Search nodes')}...">
			<div id="ws-palette"></div>
		</div>
		<div style="flex:1;position:relative;border:1px solid var(--border-color);border-radius:8px;overflow:hidden;background:var(--subtle-fg);">
			<svg id="ws-canvas" width="100%" height="100%"></svg>
			<div style="position:absolute;top:8px;left:8px;display:flex;gap:6px">
				<button class="btn btn-xs btn-default" id="ws-save">${__('Save')}</button>
				<button class="btn btn-xs btn-default" id="ws-validate">${__('Validate')}</button>
				<button class="btn btn-xs btn-primary" id="ws-publish">${__('Publish')}</button>
				<button class="btn btn-xs btn-default" id="ws-run">${__('Run')}</button>
				<span id="ws-msg" class="text-muted"></span>
			</div>
		</div>
		<div style="width:280px;border:1px solid var(--border-color);border-radius:8px;padding:8px;overflow:auto">
			<div id="ws-props"><p class="text-muted">${__('Select a node')}</p></div>
		</div>
	</div>`);

	const $ = (s) => page.main.find(s);
	const svg = document.getElementById("ws-canvas");
	const NS = "http://www.w3.org/2000/svg";

	function el(tag, attrs, parent) {
		const e = document.createElementNS(NS, tag);
		for (const k in attrs) e.setAttribute(k, attrs[k]);
		(parent || svg).appendChild(e);
		return e;
	}

	function draw() {
		svg.innerHTML = "";
		// grid dots
		for (let x = 20; x < svg.clientWidth; x += 40)
			for (let y = 20; y < svg.clientHeight; y += 40)
				el("circle", { cx: x, cy: y, r: 1, fill: "var(--border-color)" });
		// edges
		edges.forEach((e, i) => {
			const a = nodes.find(n => n.id === e.from), b = nodes.find(n => n.id === e.to);
			if (!a || !b) return;
			el("line", { x1: a.x + 70, y1: a.y + 20, x2: b.x, y2: b.y + 20,
				stroke: "#5e64ff", "stroke-width": 2, "data-edge": i });
			if (e.label) {
				const t = el("text", { x: (a.x + b.x) / 2 + 70, y: (a.y + b.y) / 2 + 16, "font-size": 10, fill: "#5e64ff" });
				t.textContent = e.label;
			}
		});
		// nodes
		nodes.forEach((n) => {
			const g = el("g", { "data-node": n.id, transform: `translate(${n.x},${n.y})`, style: "cursor:move" });
			el("rect", { width: 140, height: 40, rx: 6, fill: n.type === "start" || n.type === "end" ? "#e8f5e9" : "#fff",
				stroke: selected === n.id ? "#5e64ff" : "var(--border-color)", "stroke-width": selected === n.id ? 3 : 1 }, g);
			const t = el("text", { x: 8, y: 25, "font-size": 12, fill: "#1f272e" }, g);
			t.textContent = n.label || n.id;
			const badge = el("text", { x: 8, y: 36, "font-size": 9, fill: "#7a7f85" }, g);
			badge.textContent = n.type;
			// ports
			el("circle", { cx: 140, cy: 20, r: 5, fill: "#5e64ff" }, g);
		});
	}

	function drawPalette() {
		const q = ($("#ws-search").val() || "").toLowerCase();
		const groups = {};
		catalog.forEach(n => {
			if (q && !(n.label + n.key).toLowerCase().includes(q)) return;
			(groups[n.category] = groups[n.category] || []).push(n);
		});
		let html = "";
		for (const cat in groups)
			html += `<div class="text-muted" style="margin:6px 0 2px;font-weight:600">${cat}</div>` +
				groups[cat].map(n => `<div class="ws-node" data-key="${n.key}" style="padding:4px 8px;border:1px solid var(--border-color);border-radius:4px;margin-bottom:4px;cursor:grab;font-size:12px">${n.label}</div>`).join("");
		$("#ws-palette").html(html || `<p class="text-muted">${__('No nodes')}</p>`);
		$("#ws-palette .ws-node").on("click", function () {
			addNode($(this).data("key"));
		});
	}

	let nid = 0;
	function addNode(type) {
		const meta = catalog.find(n => n.key === type) || { label: type };
		const n = { id: "n" + (++nid), type, label: meta.label, config: {}, x: 40 + (nodes.length % 6) * 160, y: 40 + Math.floor(nodes.length / 6) * 80 };
		nodes.push(n); selected = n.id; draw(); drawProps();
	}

	function drawProps() {
		const n = nodes.find(x => x.id === selected);
		if (!n) { $("#ws-props").html(`<p class="text-muted">${__('Select a node')}</p>`); return; }
		const meta = catalog.find(c => c.key === n.type) || {};
		let html = `<b>${n.label}</b> <span class="text-muted">(${n.type})</span><hr>`;
		html += `<div class="form-group"><label>${__('Label')}</label><input class="form-control input-sm" id="wp-label" value="${(n.label || '').replace(/"/g, "&quot;")}"></div>`;
		html += `<div class="form-group"><label>${__('ID')}</label><input class="form-control input-sm" id="wp-id" value="${n.id}" disabled></div>`;
		(meta.config_schema || []).forEach(f => {
			const v = (n.config || {})[f.field] ?? "";
			const val = typeof v === "object" ? JSON.stringify(v) : v;
			if (f.fieldtype === "Select" && f.options) {
				html += `<div class="form-group"><label>${f.label || f.field}</label><select class="form-control input-sm" data-cfg="${f.field}">${f.options.split("\n").filter(Boolean).map(o => `<option ${o === v ? "selected" : ""}>${o}</option>`).join("")}</select></div>`;
			} else {
				html += `<div class="form-group"><label>${f.label || f.field}${f.reqd ? " *" : ""}</label><input class="form-control input-sm" data-cfg="${f.field}" value="${String(val).replace(/"/g, "&quot;")}"></div>`;
			}
		});
		$("#ws-props").html(html);
		$("#wp-label").on("input", function () { n.label = this.value; draw(); });
		$('[data-cfg]').on("input change", function () {
			const f = this.dataset.cfg, metaF = (meta.config_schema || []).find(s => s.field === f);
			n.config = n.config || {};
			n.config[f] = (metaF && (metaF.fieldtype === "Code" || metaF.fieldtype === "Small Text")) ? this.value : this.value;
		});
		$("#ws-props .btn-danger").remove();
		html += `<button class="btn btn-xs btn-danger" id="wp-del">${__('Delete Node')}</button>`;
		$("#ws-props").append(`<button class="btn btn-xs btn-danger" id="wp-del" style="margin-top:8px">${__('Delete Node')}</button>`);
		$("#wp-del").on("click", () => {
			nodes = nodes.filter(x => x.id !== n.id);
			edges = edges.filter(e => e.from !== n.id && e.to !== n.id);
			selected = null; draw(); drawProps();
		});
	}

	// node drag
	let drag = null;
	svg.addEventListener("mousedown", (ev) => {
		const g = ev.target.closest("[data-node]");
		if (g) {
			const n = nodes.find(x => x.id === g.dataset.node);
			selected = n.id; draw(); drawProps();
			const r = svg.getBoundingClientRect();
			drag = { n, dx: ev.clientX - r.left - n.x, dy: ev.clientY - r.top - n.y };
		} else if (linkFrom) {
			linkFrom = null; draw();
		}
	});
	svg.addEventListener("mousemove", (ev) => {
		if (!drag) return;
		const r = svg.getBoundingClientRect();
		drag.n.x = Math.max(0, ev.clientX - r.left - drag.dx);
		drag.n.y = Math.max(0, ev.clientY - r.top - drag.dy);
		draw();
	});
	window.addEventListener("mouseup", () => { drag = null; });
	// click port to link: simplified — select source then target via buttons
	svg.addEventListener("click", (ev) => {
		if (ev.target.tagName === "circle" && ev.target.parentElement && ev.target.parentElement.dataset.node) {
			const id = ev.target.parentElement.dataset.node;
			if (!linkFrom) { linkFrom = id; frappe.show_alert({message: `${__('Link from')} ${id} → ${__('click target port')}`, indicator: "blue"}, 3); }
			else if (linkFrom !== id) { edges.push({ from: linkFrom, to: id }); linkFrom = null; draw(); }
		}
	});

	$("#ws-search").on("input", drawPalette);

	function getDef() {
		return { nodes: nodes.map(n => ({ id: n.id, type: n.type, label: n.label, config: n.config, x: n.x, y: n.y })),
		         edges: edges.map(e => ({ from: e.from, to: e.to, label: e.label })) };
	}
	function setDef(d) {
		nodes = (d.nodes || []).map(n => ({ ...n, config: n.config || {} }));
		edges = d.edges || []; nid = nodes.length;
	}

	$("#ws-save").on("click", function () {
		if (!wf) return frappe.msgprint({title: "No workflow", message: "Create/select a workflow first", indicator: "orange"});
		frappe.call({ method: "frappe.client.set_value", args: { doctype: "Omnexa Workflow", name: wf.name,
			definition_json: JSON.stringify(getDef()) } }).then(() => {
			frappe.show_alert({message: "${__('Saved')}", indicator: "green"});
		});
	});
	$("#ws-validate").on("click", function () {
		frappe.call({ method: API + ".validate_definition", args: { definition_json: JSON.stringify(getDef()) } }).then(r => {
			const res = r.message;
			$("#ws-msg").text(res.valid ? "${__('Valid')}" : res.errors.join("; "));
			frappe.show_alert({message: res.valid ? "${__('Valid')}" : "${__('Invalid')}", indicator: res.valid ? "green" : "red"});
		});
	});
	$("#ws-publish").on("click", function () {
		if (!wf) return;
		$("#ws-save").trigger("click");
		frappe.call({ method: "frappe.client.set_value", args: { doctype: "Omnexa Workflow", name: wf.name, status: "Published" } }).then(() => {
			frappe.show_alert({message: "${__('Published')}", indicator: "green"});
		});
	});
	$("#ws-run").on("click", function () {
		if (!wf) return;
		$("#ws-save").trigger("click");
		frappe.call({ method: API + ".run", args: { workflow: wf.name, input_json: "{}" } }).then(r => {
			frappe.msgprint({title: "${__('Execution')}", message: r.message, indicator: "green"});
		});
	});

	// load: pick or create workflow
	frappe.call({ method: "frappe.client.get_list", args: { doctype: "Omnexa Workflow", fields: ["name", "title", "status"], limit: 50 } }).then(r => {
		const list = r.message || [];
		const opts = list.map(w => `<option value="${w.name}">${w.name} — ${w.title} (${w.status})</option>`).join("");
		$(".workflow-studio").prepend(`<div style="position:absolute;top:8px;right:8px;z-index:5">
			<select id="ws-wf" class="form-control input-sm" style="width:260px"><option value="">${__('— Select Workflow —')}</option>${opts}<option value="__new__">${__('+ New Workflow')}</option></select></div>`);
		$("#ws-wf").on("change", function () {
			const v = this.value;
			if (v === "__new__") {
				const code = prompt("${__('Workflow code')}");
				if (!code) return;
				frappe.call({ method: "frappe.client.insert", args: { doc: { doctype: "Omnexa Workflow", workflow_code: code, title: code, version: 1, status: "Draft", mode: "Executable", definition_json: "{}" } } }).then(rr => {
					wf = rr.message; location.reload();
				});
			} else if (v) {
				frappe.call({ method: "frappe.client.get", args: { doctype: "Omnexa Workflow", name: v } }).then(rr => {
					wf = rr.message;
					try { setDef(JSON.parse(wf.definition_json || "{}")); } catch (e) { nodes = []; edges = []; }
					// ensure start/end exist
					if (!nodes.find(n => n.type === "start")) addNode("start");
					if (!nodes.find(n => n.type === "end")) addNode("end");
					draw(); drawProps();
				});
			}
		});
	});

	frappe.call({ method: API + ".node_catalog" }).then(r => {
		catalog = r.message || [];
		drawPalette();
	});

	// resize redraw
	new ResizeObserver(() => draw()).observe(svg);
	draw();
};
