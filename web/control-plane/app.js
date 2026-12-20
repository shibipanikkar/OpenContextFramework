const { API_BASE_URL, API_KEY, CONTROL_PLANE_TITLE } = window.APP_CONFIG;

// Set the configurable title
if (CONTROL_PLANE_TITLE) {
  document.getElementById("control-plane-title").textContent = CONTROL_PLANE_TITLE;
}

async function api(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (API_KEY) headers["X-Backend-Api-Key"] = API_KEY;
  const res = await fetch(API_BASE_URL + path, { ...options, headers });
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  const contentType = res.headers.get("content-type") || "";
  return contentType.includes("application/json") ? res.json() : res.text();
}

let currentDomain = null;
let currentTaps = [];
let currentDynamicTaps = []; // full definitions (args_schema + config) for this domain's dynamic taps
let currentBusinessOntology = null;
let currentOntologyClass = null;
let ontologyCy = null; // the Cytoscape.js instance for the current domain's business ontology
let allowedDynamicTapSettings = null; // {base_url_settings, api_key_settings} — fetched once
let editingTapId = null; // non-null while the Add/Edit ContextTap modal is open in "edit" mode
let editingTapSource = null; // "code" | "dynamic" | null (null = Add mode) — which Save path the modal uses
let editingDomainKey = null; // non-null while the Add/Edit Domain modal is open in "edit" mode
let currentMcpServers = []; // MCP servers for the current domain
let editingMcpServerName = null; // non-null while the Add/Edit MCP Server modal is open in "edit" mode

async function loadDomains() {
  const [summaries, domains] = await Promise.all([
    api("/control-plane/ocfs"),
    api("/control-plane/domains"),
  ]);
  const domainsByKey = Object.fromEntries(domains.map((d) => [d.domain_key, d]));
  const container = document.getElementById("domains");
  container.innerHTML = "";
  summaries.forEach((d) => {
    const domainInfo = domainsByKey[d.domain_key] || {};
    const el = document.createElement("div");
    el.className = `domain-card ${d.status === "active" ? "active-status" : "coming-soon-status"}`;
    el.innerHTML = `
      <h4>${d.display_name}</h4>
      <div class="meta">${d.status.toUpperCase()} · ${d.context_tap_count} ContextTap(s)${domainInfo.has_package ? " · code-backed" : ""}</div>
      <div class="domain-card-actions">
        <button type="button" class="secondary edit-domain">Edit</button>
        ${domainInfo.has_package ? "" : `<button type="button" class="danger delete-domain">Delete</button>`}
      </div>
    `;
    el.querySelector("h4").addEventListener("click", () => selectDomain(d.domain_key));
    el.querySelector(".meta").addEventListener("click", () => selectDomain(d.domain_key));
    el.querySelector(".edit-domain").addEventListener("click", (e) => {
      e.stopPropagation();
      openEditDomainModal(domainInfo);
    });
    const deleteBtn = el.querySelector(".delete-domain");
    if (deleteBtn) {
      deleteBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteDomain(d.domain_key);
      });
    }
    container.appendChild(el);
  });
}

document.getElementById("add-domain-btn").addEventListener("click", () => openAddDomainModal());
document.getElementById("df-cancel-btn").addEventListener("click", () => closeDomainModal());

function openAddDomainModal() {
  editingDomainKey = null;
  document.getElementById("domain-modal-title").textContent = "Add Domain";
  document.getElementById("df-domain-key").value = "";
  document.getElementById("df-domain-key").disabled = false;
  document.getElementById("df-display-name").value = "";
  document.getElementById("df-description").value = "";
  document.getElementById("df-status").value = "active";
  document.getElementById("domain-modal").hidden = false;
}

function openEditDomainModal(domainInfo) {
  editingDomainKey = domainInfo.domain_key;
  document.getElementById("domain-modal-title").textContent = `Edit Domain '${domainInfo.domain_key}'`;
  document.getElementById("df-domain-key").value = domainInfo.domain_key;
  document.getElementById("df-domain-key").disabled = true;
  document.getElementById("df-display-name").value = domainInfo.display_name;
  document.getElementById("df-description").value = domainInfo.description;
  document.getElementById("df-status").value = domainInfo.status;
  document.getElementById("domain-modal").hidden = false;
}

function closeDomainModal() {
  document.getElementById("domain-modal").hidden = true;
  editingDomainKey = null;
}

document.getElementById("df-save-btn").addEventListener("click", async () => {
  const domainKey = document.getElementById("df-domain-key").value.trim();
  const payload = {
    display_name: document.getElementById("df-display-name").value.trim(),
    description: document.getElementById("df-description").value.trim(),
    status: document.getElementById("df-status").value,
  };
  try {
    if (editingDomainKey) {
      await api(`/control-plane/domains/${editingDomainKey}`, { method: "PUT", body: JSON.stringify(payload) });
    } else {
      await api("/control-plane/domains", {
        method: "POST", body: JSON.stringify({ domain_key: domainKey, ...payload }),
      });
    }
  } catch (e) {
    alert(`Could not save domain: ${e.message}`);
    return;
  }
  closeDomainModal();
  await loadDomains();
});

async function deleteDomain(domainKey) {
  if (!confirm(`Delete domain '${domainKey}'? This removes it from the registry (its config/ files are kept on disk).`)) return;
  try {
    await api(`/control-plane/domains/${domainKey}`, { method: "DELETE" });
  } catch (e) {
    alert(`Could not delete domain: ${e.message}`);
    return;
  }
  if (currentDomain === domainKey) {
    document.getElementById("domain-detail").hidden = true;
    currentDomain = null;
  }
  await loadDomains();
}

async function selectDomain(domainKey) {
  currentDomain = domainKey;

  const detail = await api(`/control-plane/ocfs/${domainKey}`);
  document.getElementById("domain-detail").hidden = false;
  document.getElementById("detail-title").textContent = `${detail.display_name} OCF (${detail.status})`;
  document.getElementById("detail-description").textContent = detail.description;

  if (detail.has_business_ontology) {
    document.getElementById("plain-ontology-view").hidden = true;
    document.getElementById("business-ontology-view").hidden = false;
    await loadBusinessOntology();
  } else {
    document.getElementById("business-ontology-view").hidden = true;
    document.getElementById("plain-ontology-view").hidden = false;
    renderOntology(detail.ontology);
  }

  currentTaps = detail.context_taps;
  currentDynamicTaps = await api(`/control-plane/ocfs/${domainKey}/dynamic-taps`);
  renderTaps(currentTaps);
  renderRelationships(detail.relationships || []);
  await loadMcpServers();
  await refreshMarkdown();
  resetOcfTestMessages();
}

// ── Tap Relationships (5th OCF section — advisory, not enforced; see
// ocf/base.py::TapRelationship) ──

function renderRelationships(relationships) {
  const container = document.getElementById("relationships-editor");
  container.innerHTML = "";
  const rows = relationships.length ? relationships : [{ from_tap_id: "", to_tap_id: "", mapping: "" }];
  rows.forEach((rel) => addRelationshipRow(rel));

  const addBtn = document.createElement("button");
  addBtn.textContent = "+ Add Relationship";
  addBtn.className = "secondary";
  addBtn.type = "button";
  addBtn.onclick = () => addRelationshipRow({ from_tap_id: "", to_tap_id: "", mapping: "" });
  container.appendChild(addBtn);
}

function addRelationshipRow(rel) {
  const container = document.getElementById("relationships-editor");
  const row = document.createElement("div");
  row.className = "entity-row relationship-row";
  const tapOptions = (currentTaps || []).map((t) => `<option value="${t.tap_id}">${t.tap_id}</option>`).join("");
  row.innerHTML = `
    <select class="rel-from"><option value="">(from tap)</option>${tapOptions}</select>
    <select class="rel-to"><option value="">(to tap)</option>${tapOptions}</select>
    <textarea class="rel-mapping" placeholder="e.g. result.results[].contentUrl -> url (pass through verbatim)">${rel.mapping || ""}</textarea>
    <button class="secondary" type="button">x</button>
  `;
  row.querySelector(".rel-from").value = rel.from_tap_id || "";
  row.querySelector(".rel-to").value = rel.to_tap_id || "";
  row.querySelector("button").onclick = () => row.remove();
  container.insertBefore(row, container.lastElementChild);
}

document.getElementById("save-relationships").addEventListener("click", async () => {
  const rows = [...document.querySelectorAll("#relationships-editor .relationship-row")];
  const relationships = rows
    .map((row) => ({
      from_tap_id: row.querySelector(".rel-from").value,
      to_tap_id: row.querySelector(".rel-to").value,
      mapping: row.querySelector(".rel-mapping").value.trim(),
    }))
    .filter((r) => r.from_tap_id && r.to_tap_id && r.mapping);
  try {
    await api(`/control-plane/ocfs/${currentDomain}/relationships`, {
      method: "PUT",
      body: JSON.stringify({ relationships }),
    });
    await refreshMarkdown();
    alert("Tap Relationships saved and OCF markdown regenerated.");
  } catch (e) {
    alert(`Could not save relationships: ${e.message}`);
  }
});

// ── Business ontology (e.g. Deliver's OWL/Turtle ontology) ──

async function loadBusinessOntology() {
  currentOntologyClass = null;
  document.getElementById("ontology-search").value = "";
  currentBusinessOntology = await api(`/control-plane/ocfs/${currentDomain}/business-ontology`);
  resetOntologyDetailPanel();
  buildOntologyGraph(currentBusinessOntology);
}

async function reloadBusinessOntology() {
  const reselect = currentOntologyClass;
  currentBusinessOntology = await api(`/control-plane/ocfs/${currentDomain}/business-ontology`);
  buildOntologyGraph(currentBusinessOntology);
  await refreshMarkdown();
  if (reselect) showClassDetail(reselect);
}

function resetOntologyDetailPanel() {
  document.getElementById("ontology-detail-empty").hidden = false;
  document.getElementById("ontology-detail-content").hidden = true;
}

function buildOntologyGraph(businessOntology) {
  const elements = [];
  businessOntology.classes.forEach((cls) => {
    elements.push({ data: { id: cls.name, label: `${cls.name}\n(${cls.attributes.length} attrs)` } });
  });
  businessOntology.relationships.forEach((rel) => {
    rel.domain_classes.forEach((from) => {
      rel.range_classes.forEach((to) => {
        elements.push({ data: { id: `${rel.name}::${from}->${to}`, source: from, target: to, label: rel.label } });
      });
    });
  });

  if (ontologyCy) ontologyCy.destroy();
  // eslint-disable-next-line no-undef
  ontologyCy = cytoscape({
    container: document.getElementById("ontology-graph"),
    elements,
    style: [
      { selector: "node", style: {
        "background-color": "#38bdf8",
        "label": "data(label)",
        "color": "#e2e8f0",
        "font-size": 9,
        "text-valign": "center",
        "text-halign": "center",
        "text-wrap": "wrap",
        "text-max-width": "64px",
        "width": 68,
        "height": 68,
        "border-width": 2,
        "border-color": "#0f172a",
      } },
      { selector: "edge", style: {
        "width": 1.5,
        "line-color": "#475569",
        "target-arrow-color": "#475569",
        "target-arrow-shape": "triangle",
        "curve-style": "bezier",
        "label": "data(label)",
        "font-size": 7,
        "color": "#94a3b8",
        "text-rotation": "autorotate",
        "text-background-color": "#0f172a",
        "text-background-opacity": 0.8,
      } },
      { selector: "node.ontology-selected", style: { "background-color": "#f59e0b", "border-color": "#f59e0b" } },
      { selector: ".ontology-faded", style: { "opacity": 0.15 } },
      { selector: ".ontology-highlighted", style: { "background-color": "#f59e0b", "line-color": "#f59e0b", "target-arrow-color": "#f59e0b" } },
    ],
    layout: { name: "cose", animate: true, animationDuration: 800, padding: 30, nodeRepulsion: 8000 },
    minZoom: 0.2,
    maxZoom: 3,
  });

  ontologyCy.on("tap", "node", (evt) => showClassDetail(evt.target.id()));
  // The cose layout's own `fit: true` default only accounts for nodes as
  // laid out *before* animation settles; re-fit once it actually stops
  // so nothing ends up just outside the visible canvas.
  ontologyCy.one("layoutstop", () => ontologyCy.fit(undefined, 30));
}

document.getElementById("ontology-zoom-in").addEventListener("click", () => {
  if (ontologyCy) ontologyCy.zoom(ontologyCy.zoom() * 1.3);
});
document.getElementById("ontology-zoom-out").addEventListener("click", () => {
  if (ontologyCy) ontologyCy.zoom(ontologyCy.zoom() / 1.3);
});
document.getElementById("ontology-fit").addEventListener("click", () => {
  if (ontologyCy) ontologyCy.fit(undefined, 30);
});
document.getElementById("ontology-fullscreen").addEventListener("click", () => {
  const panel = document.getElementById("ontology-graph-panel");
  panel.classList.toggle("fullscreen");
  // Cytoscape sizes its canvas to the container at construction time —
  // after the container itself resizes (entering/exiting fullscreen) it
  // needs an explicit nudge to pick up the new dimensions and re-fit.
  if (ontologyCy) {
    ontologyCy.resize();
    ontologyCy.fit(undefined, 30);
  }
});

function showClassDetail(className) {
  const cls = currentBusinessOntology.classes.find((c) => c.name === className);
  if (!cls) return;
  currentOntologyClass = className;

  if (ontologyCy) {
    ontologyCy.nodes().removeClass("ontology-selected");
    ontologyCy.getElementById(className).addClass("ontology-selected");
  }

  document.getElementById("ontology-detail-empty").hidden = true;
  document.getElementById("ontology-detail-content").hidden = false;

  document.getElementById("od-class-name").textContent = cls.name;
  document.getElementById("od-class-label").textContent = cls.label;
  document.getElementById("od-override-badge").hidden = !cls.is_overridden;
  document.getElementById("od-description").value = cls.description;
  document.getElementById("od-relationships").value = cls.relationships.join("\n");

  const noteSection = document.getElementById("od-editorial-note-section");
  if (cls.editorial_note) {
    noteSection.hidden = false;
    document.getElementById("od-editorial-note").textContent = cls.editorial_note;
  } else {
    noteSection.hidden = true;
  }

  document.getElementById("od-attr-count").textContent = cls.attributes.length;
  const attrsContainer = document.getElementById("od-attributes");
  attrsContainer.innerHTML = "";
  if (!cls.attributes.length) {
    attrsContainer.innerHTML = "<p>No attributes on this class.</p>";
  }
  cls.attributes.forEach((a) => {
    const row = document.createElement("div");
    row.className = "od-attribute-row";
    row.innerHTML = `
      <strong>${a.name}</strong> <span class="attr-type">[${a.range_type || "?"}]</span>
      <div class="attr-def">${a.definition || "(no definition on file)"}</div>
    `;
    attrsContainer.appendChild(row);
  });
}

document.getElementById("od-save").addEventListener("click", async () => {
  if (!currentOntologyClass) return;
  const description = document.getElementById("od-description").value;
  const relationships = document.getElementById("od-relationships").value
    .split("\n").map((s) => s.trim()).filter(Boolean);
  await api(`/control-plane/ocfs/${currentDomain}/business-ontology/classes/${currentOntologyClass}`, {
    method: "PUT",
    body: JSON.stringify({ description, relationships }),
  });
  await reloadBusinessOntology();
  alert(`'${currentOntologyClass}' override saved — ontology.yaml and the OCF markdown were regenerated.`);
});

document.getElementById("od-reset").addEventListener("click", async () => {
  if (!currentOntologyClass) return;
  await api(`/control-plane/ocfs/${currentDomain}/business-ontology/classes/${currentOntologyClass}`, { method: "DELETE" });
  await reloadBusinessOntology();
  alert(`'${currentOntologyClass}' reverted to its business (TTL) default.`);
});

document.getElementById("view-ttl-btn").addEventListener("click", async () => {
  const ttlText = await api(`/control-plane/ocfs/${currentDomain}/business-ontology/ttl`);
  const blob = new Blob([ttlText], { type: "text/plain" });
  const url = URL.createObjectURL(blob);
  window.open(url, "_blank");
});

document.getElementById("ontology-search").addEventListener("input", (e) => {
  if (!ontologyCy) return;
  const query = e.target.value.trim().toLowerCase();
  ontologyCy.elements().removeClass("ontology-faded ontology-highlighted");
  if (!query) return;

  const matched = ontologyCy.nodes().filter((n) => n.id().toLowerCase().includes(query));
  if (matched.length === 0) return;
  const neighborhood = matched.closedNeighborhood();
  ontologyCy.elements().difference(neighborhood).addClass("ontology-faded");
  matched.addClass("ontology-highlighted");
});

function renderOntology(entities) {
  const container = document.getElementById("ontology-editor");
  container.innerHTML = "";
  const rows = entities.length ? entities : [{ name: "", description: "", relationships: [] }];
  rows.forEach((entity, i) => addOntologyRow(entity, i));

  const addBtn = document.createElement("button");
  addBtn.textContent = "+ Add Entity";
  addBtn.className = "secondary";
  addBtn.type = "button";
  addBtn.onclick = () => addOntologyRow({ name: "", description: "", relationships: [] });
  container.appendChild(addBtn);
}

function addOntologyRow(entity) {
  const container = document.getElementById("ontology-editor");
  const row = document.createElement("div");
  row.className = "entity-row";
  row.innerHTML = `
    <input class="ent-name" placeholder="Entity name" value="${entity.name || ""}" />
    <textarea class="ent-desc" placeholder="Description">${entity.description || ""}</textarea>
    <textarea class="ent-rel" placeholder="Relationships (one per line)">${(entity.relationships || []).join("\n")}</textarea>
    <button class="secondary" type="button">x</button>
  `;
  row.querySelector("button").onclick = () => row.remove();
  container.insertBefore(row, container.lastElementChild);
}

document.getElementById("save-ontology").onclick = async () => {
  const rows = [...document.querySelectorAll("#ontology-editor .entity-row")];
  const entities = rows
    .map((row) => ({
      name: row.querySelector(".ent-name").value.trim(),
      description: row.querySelector(".ent-desc").value.trim(),
      relationships: row.querySelector(".ent-rel").value.split("\n").map((s) => s.trim()).filter(Boolean),
    }))
    .filter((e) => e.name);
  await api(`/control-plane/ocfs/${currentDomain}/ontology`, { method: "PUT", body: JSON.stringify({ entities }) });
  await refreshMarkdown();
  alert("Ontology saved and OCF markdown regenerated.");
};

// ── Tabs ──

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((btn) => btn.classList.toggle("active", btn.dataset.tab === tabName));
  document.querySelectorAll(".tab-panel").forEach((panel) => {
    panel.hidden = panel.dataset.tabPanel !== tabName;
  });
}

document.getElementById("tabBar").addEventListener("click", (e) => {
  const btn = e.target.closest(".tab-btn");
  if (!btn) return;
  switchTab(btn.dataset.tab);
});

function renderTaps(taps) {
  const container = document.getElementById("taps");
  container.innerHTML = "";
  if (!taps.length) {
    container.innerHTML = "<p>No ContextTaps match this filter.</p>";
    return;
  }
  taps.forEach((tap) => {
    const card = document.createElement("div");
    card.className = "tap-card";
    const semanticText = Object.entries(tap.semantic).map(([k, v]) => `${k}: ${v}`).join("\n");
    const isDynamic = tap.source === "dynamic";
    const isMcp = tap.source === "mcp";
    const badges = `<span class="tap-source-badge source-${tap.source}">${tap.source}</span>`
      + (tap.is_overridden ? '<span class="tap-source-badge override-badge-chip">overridden</span>' : "");
    const editButtonDisabled = isMcp ? 'disabled title="MCP tools are discovered from the server and cannot be edited"' : "";
    const editButtonClass = isMcp ? "secondary edit-tap disabled" : "secondary edit-tap";
    card.innerHTML = `
      <h4>${tap.tap_id} [${tap.tap_type.toUpperCase()}] ${badges}</h4>
      <p>${tap.description}</p>
      <label>Semantic glossary (one "field: meaning" per line)</label>
      <textarea class="tap-semantic" rows="4">${semanticText}</textarea>
      <label>Allowed roles (comma-separated, empty = unrestricted)</label>
      <input class="tap-roles" value="${tap.allowed_roles.join(", ")}" />
      <button type="button" class="save-tap">Save</button>
      <div class="tap-card-actions">
        <button type="button" class="${editButtonClass}" ${editButtonDisabled}>Edit</button>
        ${isDynamic ? `<button type="button" class="danger delete-tap">Delete</button>` : ""}
        ${!isDynamic && tap.is_overridden ? `<button type="button" class="secondary reset-override">Reset to Code Default</button>` : ""}
      </div>
    `;
    card.querySelector(".save-tap").onclick = () => saveTap(tap.tap_id, card);
    if (!isMcp) {
      card.querySelector(".edit-tap").onclick = () => openEditTapModal(tap.tap_id, tap.source);
    }
    if (isDynamic) {
      card.querySelector(".delete-tap").onclick = () => deleteDynamicTap(tap.tap_id);
    } else if (tap.is_overridden) {
      card.querySelector(".reset-override").onclick = () => resetTapOverride(tap.tap_id);
    }
    container.appendChild(card);
  });
}

// ── Dynamic ContextTaps (Add/Edit/Delete/Test — "api"/"graphql", no code) ──

async function loadAllowedDynamicTapSettings() {
  if (allowedDynamicTapSettings) return allowedDynamicTapSettings;
  allowedDynamicTapSettings = await api("/control-plane/dynamic-taps/allowed-settings");
  const fillSelect = (select, options, includeNone) => {
    select.innerHTML = (includeNone ? '<option value="">(none)</option>' : "") +
      options.map((o) => `<option value="${o}">${o}</option>`).join("");
  };
  fillSelect(document.getElementById("tf-api-base-url"), allowedDynamicTapSettings.base_url_settings, false);
  fillSelect(document.getElementById("tf-gql-endpoint"), allowedDynamicTapSettings.base_url_settings, false);
  fillSelect(document.getElementById("tf-a2a-agent-url"), allowedDynamicTapSettings.base_url_settings, false);
  fillSelect(document.getElementById("tf-api-key-setting"), allowedDynamicTapSettings.api_key_settings, true);
  fillSelect(document.getElementById("tf-gql-key-setting"), allowedDynamicTapSettings.api_key_settings, true);
  return allowedDynamicTapSettings;
}

function addArgRow(arg) {
  const container = document.getElementById("tf-args");
  const row = document.createElement("div");
  row.className = "tap-arg-row";
  const a = arg || { name: "", type: "string", required: true, description: "" };
  row.innerHTML = `
    <input class="arg-name" placeholder="arg_name" value="${a.name}" />
    <select class="arg-type">
      <option value="string">string</option>
      <option value="integer">integer</option>
      <option value="number">number</option>
      <option value="boolean">boolean</option>
    </select>
    <label class="inline"><input type="checkbox" class="arg-required" ${a.required ? "checked" : ""} /> required</label>
    <input class="arg-description" placeholder="description" value="${a.description || ""}" />
    <button type="button" class="secondary">x</button>
  `;
  row.querySelector(".arg-type").value = a.type;
  row.querySelector("button").onclick = () => row.remove();
  container.appendChild(row);
}

function readArgRows() {
  return [...document.querySelectorAll("#tf-args .tap-arg-row")]
    .map((row) => ({
      name: row.querySelector(".arg-name").value.trim(),
      type: row.querySelector(".arg-type").value,
      required: row.querySelector(".arg-required").checked,
      description: row.querySelector(".arg-description").value.trim(),
    }))
    .filter((a) => a.name);
}

function parseMappingLines(text) {
  const mapping = {};
  text.split("\n").map((l) => l.trim()).filter(Boolean).forEach((line) => {
    const idx = line.indexOf(":");
    if (idx > -1) mapping[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  });
  return mapping;
}

function mappingToLines(mapping) {
  return Object.entries(mapping || {}).map(([k, v]) => `${k}: ${v}`).join("\n");
}

function updateTapTypeVisibility() {
  const tapType = document.getElementById("tf-tap-type").value;
  document.getElementById("tf-api-config").hidden = tapType !== "api";
  document.getElementById("tf-graphql-config").hidden = tapType !== "graphql";
  document.getElementById("tf-a2a-config").hidden = tapType !== "a2a";
  document.getElementById("tf-mcp-config").hidden = tapType !== "mcp";
  updateApiAuthVisibility();
  updateGraphqlAuthVisibility();
  updateA2aAuthVisibility();
}

function updateApiAuthVisibility() {
  const authType = document.getElementById("tf-api-auth-type").value;
  document.getElementById("tf-api-bearer-static-config").hidden = authType !== "bearer_static";
  document.getElementById("tf-api-oauth2-config").hidden = authType !== "oauth2_client_credentials";
  document.getElementById("tf-api-basic-config").hidden = authType !== "basic";
}

function updateA2aAuthVisibility() {
  const authType = document.getElementById("tf-a2a-auth-type").value;
  document.getElementById("tf-a2a-bearer-static-config").hidden = authType !== "bearer_static";
  document.getElementById("tf-a2a-oauth2-config").hidden = authType !== "oauth2_client_credentials";
}

function updateGraphqlAuthVisibility() {
  const authType = document.getElementById("tf-gql-auth-type").value;
  document.getElementById("tf-gql-bearer-static-config").hidden = authType !== "bearer_static";
  document.getElementById("tf-gql-oauth2-config").hidden = authType !== "oauth2_client_credentials";
}

document.getElementById("tf-tap-type").addEventListener("change", updateTapTypeVisibility);
document.getElementById("tf-api-auth-type").addEventListener("change", updateApiAuthVisibility);
document.getElementById("tf-gql-auth-type").addEventListener("change", updateGraphqlAuthVisibility);
document.getElementById("tf-a2a-auth-type").addEventListener("change", updateA2aAuthVisibility);
document.getElementById("tf-add-arg").addEventListener("click", () => addArgRow());
document.getElementById("add-tap-btn").addEventListener("click", () => openAddTapModal());
document.getElementById("tf-cancel-btn").addEventListener("click", () => closeTapModal());

function setModalCodeMode(isCodeMode) {
  document.getElementById("tf-code-mode-hint").hidden = !isCodeMode;
  document.getElementById("tf-type-field").style.display = isCodeMode ? "none" : "";
  document.getElementById("tf-args-section").hidden = isCodeMode;
  document.getElementById("tf-test-section").hidden = isCodeMode;
  if (isCodeMode) {
    document.getElementById("tf-api-config").hidden = true;
    document.getElementById("tf-graphql-config").hidden = true;
    document.getElementById("tf-mcp-config").hidden = true;
  } else {
    updateTapTypeVisibility();
  }
}

async function openAddTapModal() {
  await loadAllowedDynamicTapSettings();
  editingTapId = null;
  editingTapSource = null;
  setModalCodeMode(false);
  document.getElementById("tap-modal-title").textContent = "Add ContextTap";
  document.getElementById("tf-tap-id").value = "";
  document.getElementById("tf-tap-id").disabled = false;
  document.getElementById("tf-description").value = "";
  document.getElementById("tf-tap-type").value = "api";
  document.getElementById("tf-args").innerHTML = "";
  addArgRow();
  document.getElementById("tf-api-method").value = "GET";
  document.getElementById("tf-api-base-url").value = "";
  document.getElementById("tf-api-path").value = "";
  document.getElementById("tf-api-query-params").value = "";
  document.getElementById("tf-api-fixed-query-params").value = "";
  document.getElementById("tf-api-body-template").value = "";
  document.getElementById("tf-api-headers").value = "";
  document.getElementById("tf-api-key-setting").value = "";
  document.getElementById("tf-api-key-header").value = "X-API-Key";
  document.getElementById("tf-api-auth-type").value = "none";
  document.getElementById("tf-api-token-env").value = "";
  document.getElementById("tf-api-token-url").value = "";
  document.getElementById("tf-api-client-id").value = "";
  document.getElementById("tf-api-client-secret-env").value = "";
  document.getElementById("tf-api-scope").value = "";
  document.getElementById("tf-api-username-env").value = "";
  document.getElementById("tf-api-password-env").value = "";
  document.getElementById("tf-gql-endpoint").value = "";
  document.getElementById("tf-gql-query").value = "";
  document.getElementById("tf-gql-variables").value = "";
  document.getElementById("tf-gql-fixed-variables").value = "";
  document.getElementById("tf-gql-headers").value = "";
  document.getElementById("tf-gql-key-setting").value = "";
  document.getElementById("tf-gql-key-header").value = "X-API-Key";
  document.getElementById("tf-gql-auth-type").value = "none";
  document.getElementById("tf-gql-token-env").value = "";
  document.getElementById("tf-gql-token-url").value = "";
  document.getElementById("tf-gql-client-id").value = "";
  document.getElementById("tf-gql-client-secret-env").value = "";
  document.getElementById("tf-gql-scope").value = "";
  document.getElementById("tf-a2a-agent-url").value = "";
  document.getElementById("tf-a2a-utterance-arg").value = "utterance";
  document.getElementById("tf-a2a-auth-type").value = "none";
  document.getElementById("tf-a2a-token-env").value = "";
  document.getElementById("tf-a2a-token-url").value = "";
  document.getElementById("tf-a2a-client-id").value = "";
  document.getElementById("tf-a2a-client-secret-env").value = "";
  document.getElementById("tf-a2a-scope").value = "";
  document.getElementById("tf-sample-args").value = "";
  document.getElementById("tf-test-result").hidden = true;
  updateTapTypeVisibility();
  document.getElementById("tap-modal").hidden = false;
}

async function openEditTapModal(tapId, source) {
  editingTapId = tapId;
  editingTapSource = source;

  if (source === "code") {
    // Code-defined tap: only Description/Archetype are editable (saved
    // as an override — see ocf/<domain>/config/tap_overrides.yaml).
    // Arguments/Type/Config reflect the fixed Python implementation and
    // aren't shown since there's nothing editable in them.
    const tap = currentTaps.find((t) => t.tap_id === tapId);
    if (!tap) return alert(`Could not find '${tapId}'.`);

    setModalCodeMode(true);
    document.getElementById("tap-modal-title").textContent = `Edit ContextTap '${tapId}'`;
    document.getElementById("tf-tap-id").value = tap.tap_id;
    document.getElementById("tf-tap-id").disabled = true;
    document.getElementById("tf-description").value = tap.description;
    document.getElementById("tap-modal").hidden = false;
    return;
  }

  // Dynamic tap: full definition (args_schema + config) editable.
  await loadAllowedDynamicTapSettings();
  const definition = currentDynamicTaps.find((t) => t.tap_id === tapId);
  if (!definition) return alert(`Could not find the definition for '${tapId}'.`);

  setModalCodeMode(false);
  document.getElementById("tap-modal-title").textContent = `Edit ContextTap '${tapId}'`;
  document.getElementById("tf-tap-id").value = definition.tap_id;
  document.getElementById("tf-tap-id").disabled = true; // renaming = delete + recreate, kept simple
  document.getElementById("tf-description").value = definition.description;
  document.getElementById("tf-tap-type").value = definition.tap_type;
  document.getElementById("tf-args").innerHTML = "";
  (definition.args_schema || []).forEach((a) => addArgRow(a));
  if (!definition.args_schema || !definition.args_schema.length) addArgRow();

  const c = definition.config || {};
  document.getElementById("tf-api-method").value = c.method || "GET";
  document.getElementById("tf-api-base-url").value = c.base_url_setting || "";
  document.getElementById("tf-api-path").value = c.path_template || "";
  document.getElementById("tf-api-query-params").value = mappingToLines(c.query_params);
  document.getElementById("tf-api-fixed-query-params").value = mappingToLines(c.fixed_query_params);
  document.getElementById("tf-api-body-template").value = c.body_template ? JSON.stringify(c.body_template, null, 2) : "";
  document.getElementById("tf-api-headers").value = mappingToLines(c.headers);
  document.getElementById("tf-api-key-setting").value = c.api_key_setting || "";
  document.getElementById("tf-api-key-header").value = c.api_key_header || "X-API-Key";
  const apiAuth = c.auth || { type: "none" };
  document.getElementById("tf-api-auth-type").value = apiAuth.type;
  document.getElementById("tf-api-token-env").value = apiAuth.token_env || "";
  document.getElementById("tf-api-token-url").value = apiAuth.token_url || "";
  document.getElementById("tf-api-client-id").value = apiAuth.client_id || "";
  document.getElementById("tf-api-client-secret-env").value = apiAuth.client_secret_env || "";
  document.getElementById("tf-api-scope").value = apiAuth.scope || "";
  document.getElementById("tf-api-username-env").value = apiAuth.username_env || "";
  document.getElementById("tf-api-password-env").value = apiAuth.password_env || "";
  document.getElementById("tf-gql-endpoint").value = c.endpoint_setting || "";
  document.getElementById("tf-gql-query").value = c.query || "";
  document.getElementById("tf-gql-variables").value = mappingToLines(c.variable_mapping);
  document.getElementById("tf-gql-fixed-variables").value = mappingToLines(c.fixed_variables);
  document.getElementById("tf-gql-headers").value = mappingToLines(c.headers);
  document.getElementById("tf-gql-key-setting").value = c.api_key_setting || "";
  document.getElementById("tf-gql-key-header").value = c.api_key_header || "X-API-Key";
  const gqlAuth = c.auth || { type: "none" };
  document.getElementById("tf-gql-auth-type").value = gqlAuth.type;
  document.getElementById("tf-gql-token-env").value = gqlAuth.token_env || "";
  document.getElementById("tf-gql-token-url").value = gqlAuth.token_url || "";
  document.getElementById("tf-gql-client-id").value = gqlAuth.client_id || "";
  document.getElementById("tf-gql-client-secret-env").value = gqlAuth.client_secret_env || "";
  document.getElementById("tf-gql-scope").value = gqlAuth.scope || "";
  document.getElementById("tf-a2a-agent-url").value = c.agent_url_setting || "";
  document.getElementById("tf-a2a-utterance-arg").value = c.utterance_arg || "utterance";
  const a2aAuth = c.auth || { type: "none" };
  document.getElementById("tf-a2a-auth-type").value = a2aAuth.type;
  document.getElementById("tf-a2a-token-env").value = a2aAuth.token_env || "";
  document.getElementById("tf-a2a-token-url").value = a2aAuth.token_url || "";
  document.getElementById("tf-a2a-client-id").value = a2aAuth.client_id || "";
  document.getElementById("tf-a2a-client-secret-env").value = a2aAuth.client_secret_env || "";
  document.getElementById("tf-a2a-scope").value = a2aAuth.scope || "";
  document.getElementById("tf-sample-args").value = "";
  document.getElementById("tf-test-result").hidden = true;
  updateTapTypeVisibility();
  document.getElementById("tap-modal").hidden = false;
}

function closeTapModal() {
  document.getElementById("tap-modal").hidden = true;
  editingTapId = null;
  editingTapSource = null;
}

function buildTapDefinitionFromForm() {
  const tapType = document.getElementById("tf-tap-type").value;
  const definition = {
    tap_id: document.getElementById("tf-tap-id").value.trim(),
    tap_type: tapType,
    description: document.getElementById("tf-description").value.trim(),
    args_schema: readArgRows(),
    config: {},
  };
  if (tapType === "api") {
    const apiAuthType = document.getElementById("tf-api-auth-type").value;
    const apiAuth = { type: apiAuthType };
    if (apiAuthType === "bearer_static") {
      apiAuth.token_env = document.getElementById("tf-api-token-env").value.trim() || null;
    } else if (apiAuthType === "oauth2_client_credentials") {
      apiAuth.token_url = document.getElementById("tf-api-token-url").value.trim() || null;
      apiAuth.client_id = document.getElementById("tf-api-client-id").value.trim() || null;
      apiAuth.client_secret_env = document.getElementById("tf-api-client-secret-env").value.trim() || null;
      apiAuth.scope = document.getElementById("tf-api-scope").value.trim() || null;
    } else if (apiAuthType === "basic") {
      apiAuth.username_env = document.getElementById("tf-api-username-env").value.trim() || null;
      apiAuth.password_env = document.getElementById("tf-api-password-env").value.trim() || null;
    }

    const bodyTemplateRaw = document.getElementById("tf-api-body-template").value.trim();
    let bodyTemplate = null;
    if (bodyTemplateRaw) {
      try {
        bodyTemplate = JSON.parse(bodyTemplateRaw);
      } catch (e) {
        alert(`Body template is not valid JSON: ${e.message}`);
        return null;
      }
    }

    definition.config = {
      method: document.getElementById("tf-api-method").value,
      base_url_setting: document.getElementById("tf-api-base-url").value,
      path_template: document.getElementById("tf-api-path").value.trim(),
      query_params: parseMappingLines(document.getElementById("tf-api-query-params").value),
      fixed_query_params: parseMappingLines(document.getElementById("tf-api-fixed-query-params").value),
      headers: parseMappingLines(document.getElementById("tf-api-headers").value),
      auth: apiAuth,
    };
    if (bodyTemplate !== null) {
      definition.config.body_template = bodyTemplate;
    }
    const apiKeySetting = document.getElementById("tf-api-key-setting").value;
    if (apiKeySetting) {
      definition.config.api_key_setting = apiKeySetting;
      definition.config.api_key_header = document.getElementById("tf-api-key-header").value.trim() || "X-API-Key";
    }
  } else if (tapType === "graphql") {
    const gqlAuthType = document.getElementById("tf-gql-auth-type").value;
    const gqlAuth = { type: gqlAuthType };
    if (gqlAuthType === "bearer_static") {
      gqlAuth.token_env = document.getElementById("tf-gql-token-env").value.trim() || null;
    } else if (gqlAuthType === "oauth2_client_credentials") {
      gqlAuth.token_url = document.getElementById("tf-gql-token-url").value.trim() || null;
      gqlAuth.client_id = document.getElementById("tf-gql-client-id").value.trim() || null;
      gqlAuth.client_secret_env = document.getElementById("tf-gql-client-secret-env").value.trim() || null;
      gqlAuth.scope = document.getElementById("tf-gql-scope").value.trim() || null;
    }

    definition.config = {
      endpoint_setting: document.getElementById("tf-gql-endpoint").value,
      query: document.getElementById("tf-gql-query").value,
      variable_mapping: parseMappingLines(document.getElementById("tf-gql-variables").value),
      fixed_variables: parseMappingLines(document.getElementById("tf-gql-fixed-variables").value),
      headers: parseMappingLines(document.getElementById("tf-gql-headers").value),
      auth: gqlAuth,
    };
    const apiKeySetting = document.getElementById("tf-gql-key-setting").value;
    if (apiKeySetting) {
      definition.config.api_key_setting = apiKeySetting;
      definition.config.api_key_header = document.getElementById("tf-gql-key-header").value.trim() || "X-API-Key";
    }
  } else if (tapType === "a2a") {
    const a2aAuthType = document.getElementById("tf-a2a-auth-type").value;
    const a2aAuth = { type: a2aAuthType };
    if (a2aAuthType === "bearer_static") {
      a2aAuth.token_env = document.getElementById("tf-a2a-token-env").value.trim() || null;
    } else if (a2aAuthType === "oauth2_client_credentials") {
      a2aAuth.token_url = document.getElementById("tf-a2a-token-url").value.trim() || null;
      a2aAuth.client_id = document.getElementById("tf-a2a-client-id").value.trim() || null;
      a2aAuth.client_secret_env = document.getElementById("tf-a2a-client-secret-env").value.trim() || null;
      a2aAuth.scope = document.getElementById("tf-a2a-scope").value.trim() || null;
    }

    definition.config = {
      agent_url_setting: document.getElementById("tf-a2a-agent-url").value,
      utterance_arg: document.getElementById("tf-a2a-utterance-arg").value.trim() || "utterance",
      auth: a2aAuth,
    };
  }
  return definition;
}

document.getElementById("tf-test-btn").addEventListener("click", async () => {
  const resultEl = document.getElementById("tf-test-result");
  resultEl.hidden = false;
  resultEl.textContent = "Running…";
  let sampleArgs = {};
  try {
    const raw = document.getElementById("tf-sample-args").value.trim();
    sampleArgs = raw ? JSON.parse(raw) : {};
  } catch {
    resultEl.textContent = "Sample arguments must be valid JSON, e.g. {\"dispatch_num\": \"D123\"}";
    return;
  }
  const definitionForTest = buildTapDefinitionFromForm();
  if (!definitionForTest) {
    resultEl.hidden = true;
    return;
  }
  try {
    const response = await api(`/control-plane/ocfs/${currentDomain}/dynamic-taps/test`, {
      method: "POST",
      body: JSON.stringify({ definition: definitionForTest, sample_args: sampleArgs }),
    });
    resultEl.textContent = JSON.stringify(response.result, null, 2);
  } catch (e) {
    resultEl.textContent = `Error: ${e.message}`;
  }
});

document.getElementById("tf-save-btn").addEventListener("click", async () => {
  const tapId = document.getElementById("tf-tap-id").value.trim();
  const saveBtn = document.getElementById("tf-save-btn");
  const originalText = saveBtn.textContent;
  saveBtn.textContent = "Saving…";
  saveBtn.disabled = true;
  try {
    if (editingTapSource === "code") {
      // Code-defined tap: only description, saved as an override —
      // never touches the Python tool's actual logic.
      await api(`/control-plane/ocfs/${currentDomain}/taps/${tapId}/override`, {
        method: "PUT",
        body: JSON.stringify({
          description: document.getElementById("tf-description").value.trim(),
        }),
      });
    } else {
      const definition = buildTapDefinitionFromForm();
      if (!definition) {
        saveBtn.textContent = originalText;
        saveBtn.disabled = false;
        return;
      }
      if (editingTapId) {
        await api(`/control-plane/ocfs/${currentDomain}/dynamic-taps/${editingTapId}`, {
          method: "PUT", body: JSON.stringify(definition),
        });
      } else {
        await api(`/control-plane/ocfs/${currentDomain}/dynamic-taps`, {
          method: "POST", body: JSON.stringify(definition),
        });
      }
    }
  } catch (e) {
    alert(`Could not save ContextTap: ${e.message}`);
    saveBtn.textContent = originalText;
    saveBtn.disabled = false;
    return;
  }
  saveBtn.textContent = originalText;
  saveBtn.disabled = false;
  closeTapModal();
  await selectDomain(currentDomain);
  alert(`ContextTap '${tapId}' saved and OCF markdown regenerated.`);
});

async function deleteDynamicTap(tapId) {
  if (!confirm(`Delete dynamic ContextTap '${tapId}'? This cannot be undone.`)) return;
  const deleteBtn = event.target;
  const originalText = deleteBtn.textContent;
  deleteBtn.textContent = "Deleting…";
  deleteBtn.disabled = true;
  try {
    await api(`/control-plane/ocfs/${currentDomain}/dynamic-taps/${tapId}`, { method: "DELETE" });
  } catch (e) {
    alert(`Could not delete ContextTap: ${e.message}`);
    deleteBtn.textContent = originalText;
    deleteBtn.disabled = false;
    return;
  }
  deleteBtn.textContent = originalText;
  deleteBtn.disabled = false;
  await selectDomain(currentDomain);
}

async function saveTap(tapId, card) {
  // Semantic glossary + Access control only — Description is edited via
  // the "Edit" button's modal for every tap now (code taps persist it
  // as an override; dynamic taps edit their full definition).
  const semanticLines = card.querySelector(".tap-semantic").value.split("\n").map((l) => l.trim()).filter(Boolean);
  const fields = {};
  semanticLines.forEach((line) => {
    const idx = line.indexOf(":");
    if (idx > -1) fields[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
  });
  const allowedRoles = card.querySelector(".tap-roles").value.split(",").map((r) => r.trim()).filter(Boolean);

  await api(`/control-plane/ocfs/${currentDomain}/taps/${tapId}/semantic`, { method: "PUT", body: JSON.stringify({ fields }) });
  await api(`/control-plane/ocfs/${currentDomain}/taps/${tapId}/access-control`, { method: "PUT", body: JSON.stringify({ allowed_roles: allowedRoles }) });

  // Re-fetch so the Context Taps list/counts reflect the save.
  await selectDomain(currentDomain);
  alert(`ContextTap '${tapId}' saved and OCF markdown regenerated.`);
}

async function resetTapOverride(tapId) {
  if (!confirm(`Reset '${tapId}' back to its code (Python docstring) default description?`)) return;
  await api(`/control-plane/ocfs/${currentDomain}/taps/${tapId}/override`, { method: "DELETE" });
  await selectDomain(currentDomain);
}

async function refreshMarkdown() {
  const md = await api(`/control-plane/ocfs/${currentDomain}/markdown`);
  document.getElementById("markdown-view").textContent = md;
}

document.getElementById("regenerate-markdown").onclick = async () => {
  await api(`/control-plane/ocfs/${currentDomain}/regenerate`, { method: "POST" });
  await refreshMarkdown();
};

// ── MCP Servers (Add/Edit/Delete) ──

async function loadMcpServers() {
  currentMcpServers = await api(`/control-plane/ocfs/${currentDomain}/mcp-servers`);
  renderMcpServers();
}

function renderMcpServers() {
  const container = document.getElementById("mcp-servers");
  container.innerHTML = "";
  if (!currentMcpServers.length) {
    container.innerHTML = "<p>No MCP servers registered for this domain.</p>";
    return;
  }
  currentMcpServers.forEach((server) => {
    const card = document.createElement("div");
    card.className = "tap-card";
    const authType = server.auth?.type || "none";
    const transportDetails = server.transport === "streamable_http"
      ? `URL: ${server.url || "(none)"}`
      : `Command: ${server.command || "(none)"} ${server.args?.join(" ") || ""}`;
    const connectionWarning = server.tool_count === 0
      ? `<p class="connection-error">⚠️ No tools discovered — check server URL/auth (see backend logs for errors)</p>`
      : "";
    card.innerHTML = `
      <h4>${server.server_name} <span class="tap-source-badge source-mcp">${server.transport}</span></h4>
      <div class="meta">Auth: ${authType} · ${server.tool_count} tool(s)</div>
      <p class="mcp-detail">${transportDetails}</p>
      ${connectionWarning}
      <div class="tap-card-actions">
        <button type="button" class="secondary edit-mcp">Edit</button>
        <button type="button" class="danger delete-mcp">Delete</button>
      </div>
    `;
    card.querySelector(".edit-mcp").onclick = () => openEditMcpModal(server);
    card.querySelector(".delete-mcp").onclick = () => deleteMcpServer(server.server_name);
    container.appendChild(card);
  });
}

document.getElementById("add-mcp-server-btn").addEventListener("click", () => openAddMcpModal());
document.getElementById("mf-cancel-btn").addEventListener("click", () => closeMcpModal());

function updateMcpTransportVisibility() {
  const transport = document.getElementById("mf-transport").value;
  document.getElementById("mf-streamable-http-config").hidden = transport !== "streamable_http";
  document.getElementById("mf-stdio-config").hidden = transport !== "stdio";
}

function updateMcpAuthVisibility() {
  const authType = document.getElementById("mf-auth-type").value;
  document.getElementById("mf-bearer-static-config").hidden = authType !== "bearer_static";
  document.getElementById("mf-oauth2-config").hidden = authType !== "oauth2_client_credentials";
}

document.getElementById("mf-transport").addEventListener("change", updateMcpTransportVisibility);
document.getElementById("mf-auth-type").addEventListener("change", updateMcpAuthVisibility);

function openAddMcpModal() {
  editingMcpServerName = null;
  document.getElementById("mcp-modal-title").textContent = "Add MCP Server";
  document.getElementById("mf-server-name").value = "";
  document.getElementById("mf-server-name").disabled = false;
  document.getElementById("mf-transport").value = "streamable_http";
  document.getElementById("mf-url").value = "";
  document.getElementById("mf-verify-ssl").checked = true;
  document.getElementById("mf-command").value = "";
  document.getElementById("mf-args").value = "";
  document.getElementById("mf-auth-type").value = "none";
  document.getElementById("mf-token-env").value = "";
  document.getElementById("mf-token-url").value = "";
  document.getElementById("mf-client-id").value = "";
  document.getElementById("mf-client-secret-env").value = "";
  document.getElementById("mf-scope").value = "";
  updateMcpTransportVisibility();
  updateMcpAuthVisibility();
  document.getElementById("mcp-modal").hidden = false;
}

function openEditMcpModal(server) {
  editingMcpServerName = server.server_name;
  document.getElementById("mcp-modal-title").textContent = `Edit MCP Server '${server.server_name}'`;
  document.getElementById("mf-server-name").value = server.server_name;
  document.getElementById("mf-server-name").disabled = true;
  document.getElementById("mf-transport").value = server.transport;
  document.getElementById("mf-url").value = server.url || "";
  document.getElementById("mf-verify-ssl").checked = server.verify_ssl !== false; // default true
  document.getElementById("mf-command").value = server.command || "";
  document.getElementById("mf-args").value = (server.args || []).join("\n");
  const auth = server.auth || { type: "none" };
  document.getElementById("mf-auth-type").value = auth.type;
  document.getElementById("mf-token-env").value = auth.token_env || "";
  document.getElementById("mf-token-url").value = auth.token_url || "";
  document.getElementById("mf-client-id").value = auth.client_id || "";
  document.getElementById("mf-client-secret-env").value = auth.client_secret_env || "";
  document.getElementById("mf-scope").value = auth.scope || "";
  updateMcpTransportVisibility();
  updateMcpAuthVisibility();
  document.getElementById("mcp-modal").hidden = false;
}

function closeMcpModal() {
  document.getElementById("mcp-modal").hidden = true;
  editingMcpServerName = null;
}

function buildMcpServerFromForm() {
  const transport = document.getElementById("mf-transport").value;
  const authType = document.getElementById("mf-auth-type").value;
  const server = {
    transport,
    auth: { type: authType },
  };
  if (transport === "streamable_http") {
    server.url = document.getElementById("mf-url").value.trim() || null;
    server.verify_ssl = document.getElementById("mf-verify-ssl").checked;
  } else {
    server.command = document.getElementById("mf-command").value.trim() || null;
    server.args = document.getElementById("mf-args").value.split("\n").map((s) => s.trim()).filter(Boolean);
  }
  if (authType === "bearer_static") {
    server.auth.token_env = document.getElementById("mf-token-env").value.trim() || null;
  } else if (authType === "oauth2_client_credentials") {
    server.auth.token_url = document.getElementById("mf-token-url").value.trim() || null;
    server.auth.client_id = document.getElementById("mf-client-id").value.trim() || null;
    server.auth.client_secret_env = document.getElementById("mf-client-secret-env").value.trim() || null;
    server.auth.scope = document.getElementById("mf-scope").value.trim() || null;
  }
  return server;
}

document.getElementById("mf-save-btn").addEventListener("click", async () => {
  const serverName = document.getElementById("mf-server-name").value.trim();
  if (!serverName) {
    alert("Server name is required.");
    return;
  }
  const payload = buildMcpServerFromForm();
  const saveBtn = document.getElementById("mf-save-btn");
  const originalText = saveBtn.textContent;
  saveBtn.textContent = "Saving…";
  saveBtn.disabled = true;
  try {
    if (editingMcpServerName) {
      await api(`/control-plane/ocfs/${currentDomain}/mcp-servers/${editingMcpServerName}`, {
        method: "PUT", body: JSON.stringify(payload),
      });
    } else {
      await api(`/control-plane/ocfs/${currentDomain}/mcp-servers/${serverName}`, {
        method: "PUT", body: JSON.stringify(payload),
      });
    }
  } catch (e) {
    alert(`Could not save MCP server: ${e.message}`);
    saveBtn.textContent = originalText;
    saveBtn.disabled = false;
    return;
  }
  saveBtn.textContent = originalText;
  saveBtn.disabled = false;
  closeMcpModal();
  await loadMcpServers();
  await selectDomain(currentDomain);
  alert(`MCP server '${serverName}' saved. MCP tools will appear in the Context Taps tab.`);
});

async function deleteMcpServer(serverName) {
  if (!confirm(`Delete MCP server '${serverName}'? This will remove its tools from the Context Taps tab.`)) return;
  const deleteBtn = event.target;
  const originalText = deleteBtn.textContent;
  deleteBtn.textContent = "Deleting…";
  deleteBtn.disabled = true;
  try {
    await api(`/control-plane/ocfs/${currentDomain}/mcp-servers/${serverName}`, { method: "DELETE" });
  } catch (e) {
    alert(`Could not delete MCP server: ${e.message}`);
    deleteBtn.textContent = originalText;
    deleteBtn.disabled = false;
    return;
  }
  deleteBtn.textContent = originalText;
  deleteBtn.disabled = false;
  await loadMcpServers();
  await selectDomain(currentDomain);
}

// ── Test OCF (direct OCF access — POST /ocf/{domain}/context, bypasses
// the Orchestrator's decompose/dispatch/combine so an ops user can see
// exactly which ContextTaps this domain's OCF agent calls/denies for a
// given query + role, with real arguments/results). ──

function escapeHtmlOcf(str) {
  const div = document.createElement("div");
  div.textContent = str == null ? "" : str;
  return div.innerHTML;
}

function resetOcfTestMessages() {
  const container = document.getElementById("ocf-test-messages");
  if (!container) return;
  container.innerHTML = `<p class="ocf-test-empty">Ask a question below to see how this domain's OCF agent responds.</p>`;
  const roleInput = document.getElementById("ocf-test-role");
  if (roleInput) roleInput.value = "";
}

function addOcfTestUserMessage(query) {
  const container = document.getElementById("ocf-test-messages");
  const empty = container.querySelector(".ocf-test-empty");
  if (empty) empty.remove();
  const row = document.createElement("div");
  row.className = "ocf-test-msg user";
  row.innerHTML = `<div class="ocf-test-bubble">${escapeHtmlOcf(query)}</div>`;
  container.appendChild(row);
  container.scrollTop = container.scrollHeight;
}

function addOcfTestAssistantMessage(context) {
  const container = document.getElementById("ocf-test-messages");
  const used = context.contexttaps_used || [];
  const denied = context.contexttaps_denied || [];

  const usedHtml = used.map((t) => `
    <div class="ocf-test-tap-call ${t.error ? "error" : "ok"}">
      <div class="ocf-test-tap-id">${escapeHtmlOcf(t.tap_id)} [${escapeHtmlOcf((t.tap_type || "").toUpperCase())}]</div>
      <div class="ocf-test-tap-args">args: ${escapeHtmlOcf(JSON.stringify(t.args))}</div>
      <pre class="ocf-test-tap-result">${escapeHtmlOcf(JSON.stringify(t.error ? { error: t.error } : t.result, null, 2))}</pre>
    </div>
  `).join("");

  const deniedHtml = denied.map((t) => `
    <div class="ocf-test-tap-call denied">
      <div class="ocf-test-tap-id">${escapeHtmlOcf(t.tap_id)} [${escapeHtmlOcf((t.tap_type || "").toUpperCase())}] — DENIED</div>
      <div class="ocf-test-tap-args">reason: ${escapeHtmlOcf(t.reason)}</div>
    </div>
  `).join("");

  const row = document.createElement("div");
  row.className = "ocf-test-msg assistant";
  row.innerHTML = `
    <div class="ocf-test-bubble">
      <div class="ocf-test-summary">${escapeHtmlOcf(context.summary)}</div>
      ${used.length || denied.length ? `<div class="ocf-test-taps-header">ContextTaps: ${used.length} used, ${denied.length} denied</div>` : ""}
      ${usedHtml}
      ${deniedHtml}
    </div>
  `;
  container.appendChild(row);
  container.scrollTop = container.scrollHeight;
}

function addOcfTestErrorMessage(message) {
  const container = document.getElementById("ocf-test-messages");
  const row = document.createElement("div");
  row.className = "ocf-test-msg assistant";
  row.innerHTML = `<div class="ocf-test-bubble ocf-test-error">${escapeHtmlOcf(message)}</div>`;
  container.appendChild(row);
  container.scrollTop = container.scrollHeight;
}

async function askOcfDirectly(query) {
  if (!currentDomain) return;
  addOcfTestUserMessage(query);
  const role = document.getElementById("ocf-test-role").value.trim() || null;
  const sendBtn = document.getElementById("ocf-test-send-btn");
  const originalText = sendBtn.textContent;
  sendBtn.disabled = true;
  sendBtn.textContent = "Thinking…";
  try {
    const context = await api(`/ocf/${currentDomain}/context`, {
      method: "POST",
      body: JSON.stringify({ query, role, session_id: `control-plane-test-${currentDomain}` }),
    });
    addOcfTestAssistantMessage(context);
  } catch (e) {
    addOcfTestErrorMessage(`Error: ${e.message}`);
  } finally {
    sendBtn.disabled = false;
    sendBtn.textContent = originalText;
  }
}

document.getElementById("ocf-test-composer").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = document.getElementById("ocf-test-input");
  const query = input.value.trim();
  if (!query) return;
  input.value = "";
  askOcfDirectly(query);
});

document.getElementById("ocf-test-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    document.getElementById("ocf-test-composer").requestSubmit();
  }
});

// ── Test LLM Connectivity (standalone, domain-agnostic — see
// common/llm_connectivity.py) + Active Model (common/active_model.py,
// promotes a verified model to be what the real Orchestrator/Sub
// Agent/OCF pipeline uses — no .env edit/restart needed) ──

let llmTestModelsLoaded = false;
let llmModelLabels = {};
let lastTestedModel = null;

async function refreshActiveModelStatus() {
  const active = await api("/control-plane/llm-connectivity/active-model");
  const statusEl = document.getElementById("llm-active-model-status");
  if (active.model_key) {
    const label = llmModelLabels[active.model_key] || active.model_key;
    statusEl.innerHTML = `🟢 Active model for OCF: <strong>${escapeHtmlOcf(label)}</strong> <button type="button" class="secondary" id="llm-clear-active-btn">Reset to .env default</button>`;
    document.getElementById("llm-clear-active-btn").addEventListener("click", async () => {
      await api("/control-plane/llm-connectivity/active-model", { method: "DELETE" });
      await refreshActiveModelStatus();
    });
  } else {
    statusEl.innerHTML = `⚪ Active model for OCF: <strong>LLM_MODEL from .env</strong> (no override set)`;
  }
}

async function openLlmConnectivityModal() {
  if (!llmTestModelsLoaded) {
    const models = await api("/control-plane/llm-connectivity/models");
    const select = document.getElementById("llm-test-model");
    select.innerHTML = models.map((m) => `<option value="${m.key}">${m.label}</option>`).join("");
    llmModelLabels = Object.fromEntries(models.map((m) => [m.key, m.label]));
    llmTestModelsLoaded = true;
  }
  await refreshActiveModelStatus();
  document.getElementById("llm-test-result").hidden = true;
  document.getElementById("llm-connectivity-modal").hidden = false;
}

function closeLlmConnectivityModal() {
  document.getElementById("llm-connectivity-modal").hidden = true;
}

document.getElementById("open-llm-connectivity-btn").addEventListener("click", openLlmConnectivityModal);
document.getElementById("llm-test-close-btn").addEventListener("click", closeLlmConnectivityModal);

document.getElementById("llm-test-run-btn").addEventListener("click", async () => {
  const model = document.getElementById("llm-test-model").value;
  const question = document.getElementById("llm-test-question").value.trim();
  const resultEl = document.getElementById("llm-test-result");
  const metaEl = resultEl.querySelector(".llm-test-meta");
  const preEl = resultEl.querySelector("pre");
  const setActiveBtn = document.getElementById("llm-set-active-btn");
  const runBtn = document.getElementById("llm-test-run-btn");
  const originalText = runBtn.textContent;
  runBtn.disabled = true;
  runBtn.textContent = "Testing…";
  resultEl.hidden = false;
  resultEl.className = "llm-test-result";
  setActiveBtn.hidden = true;
  metaEl.textContent = "Running…";
  preEl.textContent = "";
  try {
    const result = await api("/control-plane/llm-connectivity/test", {
      method: "POST",
      body: JSON.stringify({ model, question }),
    });
    resultEl.className = `llm-test-result ${result.ok ? "ok" : "fail"}`;
    if (result.ok) {
      metaEl.textContent = `✅ ${result.model} responded in ${Math.round(result.latency_ms)}ms`;
      preEl.textContent = result.response_text;
      lastTestedModel = result.model;
      setActiveBtn.hidden = false;
      setActiveBtn.textContent = "✅ Set as Active Model for OCF";
    } else {
      metaEl.textContent = `❌ ${result.model} failed after ${Math.round(result.latency_ms)}ms`;
      preEl.textContent = result.error;
    }
  } catch (e) {
    resultEl.className = "llm-test-result fail";
    metaEl.textContent = "❌ Request failed";
    preEl.textContent = e.message;
  } finally {
    runBtn.disabled = false;
    runBtn.textContent = originalText;
  }
});

document.getElementById("llm-set-active-btn").addEventListener("click", async () => {
  if (!lastTestedModel) return;
  const btn = document.getElementById("llm-set-active-btn");
  const originalText = btn.textContent;
  btn.disabled = true;
  btn.textContent = "Setting…";
  try {
    await api("/control-plane/llm-connectivity/active-model", {
      method: "PUT",
      body: JSON.stringify({ model_key: lastTestedModel }),
    });
    await refreshActiveModelStatus();
    btn.textContent = "✅ Active!";
  } catch (e) {
    alert(`Could not set active model: ${e.message}`);
    btn.textContent = originalText;
  } finally {
    btn.disabled = false;
  }
});

loadDomains();
