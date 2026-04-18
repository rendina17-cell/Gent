const FIELD_IDS = [
  "make", "model", "serial", "engine_make", "engine_model",
  "kw_rating", "voltage", "phase", "hz", "year", "other_specs",
];

const fileInput = document.getElementById("placard-file");
const fileName = document.getElementById("file-name");
const extractBtn = document.getElementById("extract-btn");
const extractStatus = document.getElementById("extract-status");
const preview = document.getElementById("placard-preview");
const lookupBtn = document.getElementById("lookup-btn");
const partsRequest = document.getElementById("parts_request");
const resultsCard = document.getElementById("results-card");
const resultsMessage = document.getElementById("results-message");
const resultsContainer = document.getElementById("results-container");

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
  body.parts_request = partsRequest.value.trim() || "all common maintenance parts";

  lookupBtn.disabled = true;
  lookupBtn.textContent = "Searching…";
  resultsCard.hidden = false;
  resultsMessage.textContent = "";
  resultsContainer.innerHTML = '<div class="status">Claude is searching the web for part numbers and prices. This may take 30–60 seconds…</div>';

  try {
    const res = await fetch("/api/lookup-parts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }
    const data = await res.json();
    renderResults(data);
  } catch (e) {
    resultsContainer.innerHTML = "";
    resultsMessage.textContent = `Lookup failed: ${e.message}`;
  } finally {
    lookupBtn.disabled = false;
    lookupBtn.textContent = "Look up parts";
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
  const parts = data.parts || [];
  resultsMessage.textContent = data.message || "";

  if (parts.length === 0) {
    resultsContainer.innerHTML = '<p>No parts returned.</p>';
    return;
  }

  const rows = parts.map((p) => {
    const priceRange = formatPrice(p.price_low_usd, p.price_high_usd);
    const src = p.source_url
      ? `<a href="${escapeAttr(p.source_url)}" target="_blank" rel="noopener noreferrer">link</a>`
      : "";
    const confClass = p.confidence ? `conf-${p.confidence}` : "";
    return `
      <tr>
        <td>${escapeHtml(p.name || "")}</td>
        <td>${escapeHtml(p.part_number || "")}</td>
        <td>${escapeHtml(p.oem_or_aftermarket || "")}</td>
        <td>${priceRange}</td>
        <td>${src}</td>
        <td>${escapeHtml(p.notes || "")}</td>
        <td class="${confClass}">${escapeHtml(p.confidence || "")}</td>
      </tr>`;
  }).join("");

  resultsContainer.innerHTML = `
    <table>
      <thead>
        <tr>
          <th>Part</th><th>Part #</th><th>OEM/After</th><th>Price (USD)</th>
          <th>Source</th><th>Notes</th><th>Confidence</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>
    </table>`;
}

function formatPrice(low, high) {
  if (low == null && high == null) return "";
  if (low != null && high != null && low !== high) {
    return `$${low.toFixed(2)} – $${high.toFixed(2)}`;
  }
  const v = low != null ? low : high;
  return `$${v.toFixed(2)}`;
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

function escapeAttr(s) {
  return escapeHtml(s);
}
