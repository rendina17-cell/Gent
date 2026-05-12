const FIELD_IDS = [
  "make", "model", "serial", "engine_make", "engine_model",
  "kw_rating", "voltage", "phase", "hz", "year", "other_specs",
];

const PART_CATEGORIES = [
  "Filters", "Ignition", "Fluids", "3-Year PM",
  "Repair Primary", "Repair Ancillary", "Other",
];

const fileInput = document.getElementById("placard-file");
const fileName = document.getElementById("file-name");
const extractBtn = document.getElementById("extract-btn");
const extractStatus = document.getElementById("extract-status");
const preview = document.getElementById("placard-preview");
const lookupBtn = document.getElementById("lookup-btn");
const partsRequest = document.getElementById("parts_request");
const repairTarget = document.getElementById("repair_target");
const repairRow = document.getElementById("repair-row");
const customRow = document.getElementById("custom-row");
const resultsCard = document.getElementById("results-card");
const resultsMessage = document.getElementById("results-message");
const unitBanner = document.getElementById("unit-stats-banner");
const summaryBanner = document.getElementById("service-summary-banner");
const repairBanner = document.getElementById("repair-config-banner");
const partsContainer = document.getElementById("parts-container");
const fluidsContainer = document.getElementById("fluids-container");
const notesContainer = document.getElementById("notes-container");

const apikeyToggle = document.getElementById("apikey-toggle");
const apikeyPanel = document.getElementById("apikey-panel");
const apikeyChevron = document.getElementById("apikey-chevron");
const apikeyInput = document.getElementById("api-key-input");
const apikeyClearBtn = document.getElementById("apikey-clear-btn");

const LS_KEY = "gent_api_key";
apikeyInput.value = localStorage.getItem(LS_KEY) || "";

apikeyToggle.addEventListener("click", () => toggleApiKeyPanel());
apikeyInput.addEventListener("input", () => {
  const v = apikeyInput.value.trim();
  if (v) localStorage.setItem(LS_KEY, v);
  else localStorage.removeItem(LS_KEY);
});
apikeyClearBtn.addEventListener("click", () => {
  apikeyInput.value = "";
  localStorage.removeItem(LS_KEY);
});

function toggleApiKeyPanel(forceOpen) {
  const open = forceOpen !== undefined ? forceOpen : apikeyPanel.hidden;
  apikeyPanel.hidden = !open;
  apikeyChevron.textContent = open ? "▼" : "▶";
}

document.querySelectorAll('input[name="service_type"]').forEach((el) => {
  el.addEventListener("change", updateConditionalFields);
});
updateConditionalFields();

function updateConditionalFields() {
  const t = currentServiceType();
  repairRow.hidden = t !== "repair";
  customRow.hidden = !(t === "custom" || t === "repair");
}

function currentServiceType() {
  const checked = document.querySelector('input[name="service_type"]:checked');
  return checked ? checked.value : "annual";
}

fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  if (!file) {
    fileName.textContent = "No file chosen";
    extractBtn.disabled = true;
    preview.hidden = true;
    return;
  }
  fileName.textContent = file.name;
  extractBtn.disabled = false;
  const reader = new FileReader();
  reader.onload = (e) => {
    preview.src = e.target.result;
    preview.hidden = false;
  };
  reader.readAsDataURL(file);
});

extractBtn.addEventListener("click", async () => {
  const file = fileInput.files[0];
  if (!file) return;
  setStatus("Extracting placard fields…", "");
  extractBtn.disabled = true;

  const form = new FormData();
  form.append("image", file);

  try {
    const res = await fetch("/api/extract-placard", { method: "POST", body: form });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    const data = await res.json();
    fillFields(data);
    setStatus("Fields extracted — review and edit before lookup.", "ok");
  } catch (e) {
    setStatus(`Extraction failed: ${e.message}`, "error");
  } finally {
    extractBtn.disabled = false;
  }
});

lookupBtn.addEventListener("click", async () => {
  const body = collectFields();
  body.service_type = currentServiceType();
  body.repair_target = repairTarget.value.trim();
  body.parts_request = partsRequest.value.trim();

  if (body.service_type === "repair" && !body.repair_target) {
    alert("Enter a repair target (e.g. 'water pump').");
    return;
  }

  lookupBtn.disabled = true;
  lookupBtn.textContent = "Searching…";
  resultsCard.hidden = false;
  resultsMessage.textContent = "";
  unitBanner.hidden = true;
  summaryBanner.hidden = true;
  repairBanner.hidden = true;
  partsContainer.innerHTML = '<div class="status">Claude is searching OEM portals, parts catalogs, cross-reference databases, and retailer pricing. This typically takes 90–180 seconds — the model runs up to 20 web searches per request.</div>';
  fluidsContainer.innerHTML = "";
  notesContainer.innerHTML = "";

  try {
    const apiKey = (localStorage.getItem(LS_KEY) || "").trim();
    const startRes = await fetch("/api/lookup-parts", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(apiKey ? { "X-Api-Key": apiKey } : {}),
      },
      body: JSON.stringify(body),
    });
    if (startRes.status === 402) {
      toggleApiKeyPanel(true);
      partsContainer.innerHTML = "";
      resultsMessage.textContent =
        "A new lookup requires your Anthropic API key. Enter it above and try again.";
      return;
    }
    if (!startRes.ok) {
      const err = await startRes.json().catch(() => ({ detail: startRes.statusText }));
      throw new Error(err.detail || `HTTP ${startRes.status}`);
    }
    const { job_id } = await startRes.json();

    // Poll until complete or error (max 6 minutes)
    const MAX_POLL_SECONDS = 360;
    let elapsed = 0;
    while (elapsed < MAX_POLL_SECONDS) {
      await new Promise((r) => setTimeout(r, 4000));
      elapsed += 4;
      partsContainer.querySelector(".status") &&
        (partsContainer.querySelector(".status").textContent =
          `Claude is searching… (${elapsed}s elapsed)`);

      const pollRes = await fetch(`/api/job/${job_id}`);
      if (!pollRes.ok) throw new Error(`Poll failed: HTTP ${pollRes.status}`);
      const job = await pollRes.json();

      if (job.status === "complete") {
        renderResults(job.result);
        break;
      }
      if (job.status === "error") {
        throw new Error(job.detail || "Lookup failed.");
      }
    }
    if (elapsed >= MAX_POLL_SECONDS) {
      throw new Error("Lookup timed out after 6 minutes. The server may still be working — try refreshing.");
    }
  } catch (e) {
    partsContainer.innerHTML = "";
    resultsMessage.textContent = `Lookup failed: ${e.message}`;
  } finally {
    lookupBtn.disabled = false;
    lookupBtn.textContent = "Generate Parts Report";
  }
});

function fillFields(data) {
  for (const id of FIELD_IDS) {
    if (data[id] != null && data[id] !== "") {
      document.getElementById(id).value = data[id];
    }
  }
}

function collectFields() {
  const out = {};
  for (const id of FIELD_IDS) {
    const val = document.getElementById(id).value.trim();
    if (val) out[id] = val;
  }
  return out;
}

function setStatus(msg, cls) {
  extractStatus.textContent = msg;
  extractStatus.className = `status ${cls || ""}`.trim();
}

function renderResults(data) {
  resultsMessage.textContent = data.message || "";
  const parts = data.parts || [];
  const fluids = data.fluid_specs || [];

  // Unit stats banner
  const us = data.unit_stats;
  if (us && (us.make_model || us.engine || us.serial)) {
    unitBanner.innerHTML = `
      <div class="unit-line"><span class="lbl">Unit:</span> ${escapeHtml(us.make_model || "")}</div>
      ${us.engine ? `<div class="unit-line"><span class="lbl">Engine:</span> ${escapeHtml(us.engine)}</div>` : ""}
      ${us.serial ? `<div class="unit-line"><span class="lbl">Serial:</span> ${escapeHtml(us.serial)}</div>` : ""}
    `;
    unitBanner.hidden = false;
  }

  // Service summary banner — totals, oil, coolant, coolant filter
  renderSummaryBanner(data, parts, fluids);

  // Repair config banner
  const rc = data.repair_config;
  if (rc && (rc.repair_name || rc.pro_tip)) {
    repairBanner.innerHTML = `
      ${rc.repair_name ? `<div class="repair-name">Repair: ${escapeHtml(rc.repair_name)}</div>` : ""}
      ${rc.pro_tip ? `<div class="pro-tip"><strong>Pro tip:</strong> ${escapeHtml(rc.pro_tip)}</div>` : ""}
    `;
    repairBanner.hidden = false;
  }

  // Fluids FIRST (more visible than buried under parts)
  if (fluids.length > 0) {
    const rows = fluids.map((f) => `
      <tr>
        <td>${escapeHtml(f.fluid_type || "")}</td>
        <td><strong>${escapeHtml(f.quantity || "")}</strong></td>
        <td>${escapeHtml(f.spec || "")}</td>
        <td>${escapeHtml(f.notes || "")}</td>
      </tr>`).join("");
    fluidsContainer.innerHTML = `
      <h3 class="section-title">Fluid Specs</h3>
      <table>
        <thead>
          <tr><th>Fluid</th><th>Quantity</th><th>Spec</th><th>Notes</th></tr>
        </thead>
        <tbody>${rows}</tbody>
      </table>`;
  } else {
    fluidsContainer.innerHTML = "";
  }

  // Parts grouped by category
  if (parts.length === 0) {
    partsContainer.innerHTML = '<p class="empty">No parts returned.</p>';
  } else {
    const groups = groupByCategory(parts);
    partsContainer.innerHTML = `<h3 class="section-title">Parts</h3>` +
      groups.map(({ category, items }) => renderPartsGroup(category, items)).join("");
  }

  // Technical notes
  if (data.notes) {
    notesContainer.innerHTML = `
      <h3 class="section-title">Technical Notes</h3>
      <div class="notes">${escapeHtml(data.notes).replace(/\n/g, "<br>")}</div>`;
  } else {
    notesContainer.innerHTML = "";
  }
}

function renderSummaryBanner(data, parts, fluids) {
  let totalLow = data.total_price_low_usd;
  let totalHigh = data.total_price_high_usd;
  if (totalLow == null || totalHigh == null) {
    let lo = 0, hi = 0, anyPriced = false;
    for (const p of parts) {
      if (p.price_low_usd != null) { lo += Number(p.price_low_usd); anyPriced = true; }
      if (p.price_high_usd != null) { hi += Number(p.price_high_usd); anyPriced = true; }
    }
    if (anyPriced) { totalLow = lo; totalHigh = hi; }
  }

  const oil = fluids.find((f) => (f.fluid_type || "").toLowerCase().includes("oil"));
  const coolant = fluids.find((f) => (f.fluid_type || "").toLowerCase().includes("coolant"));

  const lines = [];
  if (data.service_summary) {
    lines.push(`<div class="summary-headline">${escapeHtml(data.service_summary)}</div>`);
  }
  if (totalLow != null && totalHigh != null) {
    lines.push(`<div class="summary-line"><span class="lbl">Estimated parts cost:</span> <strong>${formatPrice(totalLow, totalHigh) || "—"}</strong> <span class="muted">(${parts.length} part${parts.length === 1 ? "" : "s"})</span></div>`);
  } else if (parts.length) {
    lines.push(`<div class="summary-line"><span class="lbl">Parts:</span> ${parts.length}</div>`);
  }
  if (oil) {
    lines.push(`<div class="summary-line"><span class="lbl">Oil:</span> <strong>${escapeHtml(oil.quantity || "—")}</strong> ${oil.spec ? "of " + escapeHtml(oil.spec) : ""}</div>`);
  }
  if (coolant) {
    lines.push(`<div class="summary-line"><span class="lbl">Coolant:</span> <strong>${escapeHtml(coolant.quantity || "—")}</strong> ${coolant.spec ? "of " + escapeHtml(coolant.spec) : ""}</div>`);
  }
  if (data.coolant_filter_required === true) {
    lines.push(`<div class="summary-line"><span class="lbl">Coolant filter:</span> <strong>Required.</strong> ${escapeHtml(data.coolant_filter_note || "")}</div>`);
  } else if (data.coolant_filter_required === false) {
    lines.push(`<div class="summary-line muted"><span class="lbl">Coolant filter:</span> Not required for this engine.</div>`);
  }

  if (lines.length === 0) {
    summaryBanner.hidden = true;
    summaryBanner.innerHTML = "";
    return;
  }
  summaryBanner.innerHTML = lines.join("");
  summaryBanner.hidden = false;
}

function groupByCategory(parts) {
  const map = new Map();
  for (const p of parts) {
    const cat = p.category || "Other";
    if (!map.has(cat)) map.set(cat, []);
    map.get(cat).push(p);
  }
  const ordered = [];
  for (const cat of PART_CATEGORIES) {
    if (map.has(cat)) {
      ordered.push({ category: cat, items: map.get(cat) });
      map.delete(cat);
    }
  }
  for (const [cat, items] of map.entries()) {
    ordered.push({ category: cat, items });
  }
  return ordered;
}

function renderPartsGroup(category, items) {
  const rows = items.map((p) => {
    const priceRange = formatPrice(p.price_low_usd, p.price_high_usd);
    const src = p.source_url
      ? `<a href="${escapeAttr(p.source_url)}" target="_blank" rel="noopener noreferrer">link</a>`
      : "";
    const verifiedCell = renderVerified(p);
    const oem = p.unverified_reason && !p.oem_part_number
      ? `<span class="unverified">${escapeHtml(p.unverified_reason)}</span>`
      : escapeHtml(p.oem_part_number || "");
    return `
      <tr>
        <td>${escapeHtml(p.name || "")}</td>
        <td>${p.qty != null ? escapeHtml(String(p.qty)) : ""}</td>
        <td>${oem}</td>
        <td>${escapeHtml(p.cross_reference || "")}</td>
        <td>${priceRange}</td>
        <td>${src}</td>
        <td>${verifiedCell}</td>
        <td>${escapeHtml(p.notes || "")}</td>
      </tr>`;
  }).join("");

  return `
    <h4 class="cat-title">${escapeHtml(category)}</h4>
    <table>
      <thead>
        <tr>
          <th>Item</th><th>Qty</th><th>OEM Part #</th><th>Cross-Ref (Baldwin/NAPA)</th>
          <th>Price (USD)</th><th>Source</th><th>Verified</th><th>Notes</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function renderVerified(p) {
  if (p.verified === true) return '<span class="ok">Verified</span>';
  if (p.verified === false) {
    const reason = p.unverified_reason || "MANUAL LOOKUP REQUIRED";
    return `<span class="warn" title="${escapeAttr(reason)}">Unverified</span>`;
  }
  return "";
}

function formatPrice(low, high) {
  if (low == null && high == null) return "";
  if (low != null && high != null && low !== high) {
    return `$${Number(low).toFixed(2)} – $${Number(high).toFixed(2)}`;
  }
  const v = low != null ? low : high;
  return `$${Number(v).toFixed(2)}`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function escapeAttr(s) {
  return escapeHtml(s);
}
