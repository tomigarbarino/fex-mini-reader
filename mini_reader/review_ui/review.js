const get = (id) => document.getElementById(id);
const fields = {
  provider_name: "Razón social",
  provider_cuit: "CUIT",
  invoice_number: "Número",
  date: "Fecha de emisión",
  currency: "Moneda",
  total_amount: "Importe total",
  line_items: "Detalle",
};
const decimals = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 12 });
const currencyAmount = new Intl.NumberFormat("es-AR", { minimumFractionDigits: 2, maximumFractionDigits: 12 });
const ocr = get("ocr");
const cuit = get("cuit");
const baseline = get("baseline-json");
const compare = get("compare");
const file = get("file");
const error = get("error");
const rowHolder = get("result-rows");
const resultsGrid = get("results-grid");
const manual = get("manual");
const reviewDialog = get("review-dialog");
const reviewLabels = {
  invalid_issue_date: "Fecha de emisión inválida",
  provider_cuit_mismatch: "CUIT extraído distinto del emisor confirmado",
  extracted_total_missing: "La extracción quedó sin total",
  conflicting_printed_totals: "La factura tiene más de un total posible",
  non_finite_amount: "Importe numérico inválido",
};
const exampleClient = get("example-client");
const exampleButtons = [...document.querySelectorAll("[data-example]")];
let liveReady = false;
let busy = false;
let lastExample = "";
let scope = null;
let flowId = crypto.randomUUID();
let dialogFocus;

async function call(url, options) {
  const response = await fetch(url, { cache: "no-store", ...options });
  const data = await response.json().catch(() => {
    throw new Error("El servidor local devolvió una respuesta ilegible.");
  });
  if (!response.ok) throw new Error(data.error || "No pude completar la operación.");
  return data;
}

function showError(message = "") {
  error.textContent = message;
  error.hidden = !message;
}

function showDialog(title, detail, { focus, action = "Volver", issues = [] } = {}) {
  get("dialog-title").textContent = title;
  get("dialog-detail").textContent = detail;
  get("dialog-action").textContent = action;
  const list = get("dialog-issues");
  list.replaceChildren(...issues.map((issue) => {
    const item = document.createElement("li");
    item.textContent = reviewLabels[issue] || issue;
    return item;
  }));
  list.hidden = !issues.length;
  dialogFocus = focus;
  if (!reviewDialog.open) reviewDialog.showModal();
}

reviewDialog.addEventListener("close", () => {
  dialogFocus?.focus();
  dialogFocus = undefined;
});

function updateControls() {
  const useJson = Boolean(pastedBaseline());
  const validCuit = /^(?:[0-9]{11}|[0-9]{2}-[0-9]{8}-[0-9])$/.test(cuit.value.trim());
  compare.disabled = busy || (!liveReady && !useJson) || !validCuit || !ocr.value.trim();
  compare.textContent = useJson ? "Comparar JSON" : "Comparar extracción";
  get("file-select").disabled = busy;
  exampleClient.disabled = busy;
  for (const field of [ocr, cuit, baseline]) field.readOnly = busy;
  for (const button of exampleButtons) button.disabled = busy;
  for (const button of get("candidate-options").children) button.disabled = busy;

  const notes = [];
  if (scope) notes.push("Cuenta activa: " + scope.organizationId + " / " + scope.clientId + ".");
  if (useJson) notes.push("El JSON se compara en esta computadora.");
  else if (liveReady) notes.push("Al comparar, el texto y el CUIT se envían a Claude.");
  else notes.push("Probá un ejemplo o pegá una extracción JSON.");
  get("configuration-note").textContent = notes.join(" ");
}

function pastedBaseline() {
  return manual.open ? baseline.value.trim() : "";
}

async function perform(action, failure = {}) {
  if (busy) return;
  busy = true;
  showError();
  updateControls();
  resultsGrid.setAttribute("aria-busy", "true");
  try {
    await action();
  } catch (err) {
    const message = err.message || "No se pudo conectar con Mini Reader.";
    showError(message);
    showDialog(failure.title || "No se pudo completar la operación", message, failure);
  } finally {
    busy = false;
    resultsGrid.setAttribute("aria-busy", "false");
    updateControls();
    document.dispatchEvent(new Event("fex:operation"));
  }
}

function renderValue(cell, field, value) {
  if (Array.isArray(value) && value.length) {
    const list = document.createElement("ul");
    for (const item of value) {
      const line = document.createElement("li");
      line.textContent = item.description;
      const detail = document.createElement("small");
      const units = item.quantity == null ? "—" : decimals.format(item.quantity);
      const price = item.unit_price == null ? "—" : currencyAmount.format(item.unit_price);
      const amount = item.amount == null ? "—" : currencyAmount.format(item.amount);
      detail.textContent = "Cant. " + units + " · Unit. " + price + " · Importe " + amount;
      line.append(detail);
      list.append(line);
    }
    cell.append(list);
  } else if (value == null || value === "" || Array.isArray(value)) {
    cell.textContent = "—";
    cell.classList.add("empty");
  } else {
    cell.textContent = field === "total_amount" ? currencyAmount.format(value) : value;
  }
}

function draw(data = {}) {
  const changes = new Set(data.changedFields || []);
  const rows = Object.entries(fields).map(([field, label]) => {
    const row = document.createElement("tr");
    row.dataset.field = field;
    const header = document.createElement("th");
    header.scope = "row";
    header.textContent = label;
    const before = document.createElement("td");
    const after = document.createElement("td");
    renderValue(before, field, data.baseline?.[field]);
    renderValue(after, field, data.corrected?.[field]);
    if (changes.has(field)) {
      before.classList.add("changed-before");
      after.classList.add("changed-after");
      const mark = document.createElement("span");
      mark.className = "tag change-label";
      mark.textContent = "Regla aplicada";
      after.append(mark);
    }
    row.append(header, before, after);
    return row;
  });
  rowHolder.replaceChildren(...rows);
  const count = get("change-count");
  count.hidden = !data.mode;
  count.textContent = changes.size === 1 ? "1 cambio" : changes.size + " cambios";
  const detail = get("result-detail");
  if (data.mode === "example") {
    detail.textContent = data.exampleClient ? "Ejemplo sintético · " + data.exampleClient : "Ejemplo sintético";
  } else if (data.mode === "manual") {
    detail.textContent = "Comparación a partir del JSON que pegaste.";
  } else if (data.mode === "live") {
    detail.textContent = "Extracción de Claude · " + data.model;
  } else {
    detail.textContent = "Una misma extracción para las dos columnas.";
  }
  const result = get("result-status");
  result.hidden = !data.mode || changes.size > 0;
  result.textContent = data.hasRulesForProvider
    ? "Las reglas de la cuenta no produjeron cambios para este texto."
    : "La cuenta seleccionada no tiene reglas para ese CUIT.";
  document.dispatchEvent(new CustomEvent("fex:diagnostics", { detail: data.diagnostics || [] }));
}

function showCuits(candidates, issuerMissing = false) {
  const options = candidates.map((value) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button small";
    button.textContent = value;
    button.addEventListener("click", () => { cuit.value = value; draw(); });
    return button;
  });
  get("candidate-options").replaceChildren(...options);
  get("candidates").hidden = !candidates.length || (candidates.length < 2 && !issuerMissing);
  cuit.value = candidates.length === 1 && !issuerMissing ? candidates[0] : "";
}

function readUpload(upload) {
  if (!upload || busy) return;
  if (upload.size > 20 * 1024 * 1024) {
    showError("El archivo supera el límite de 20 MB.");
    showDialog("No se pudo cargar la factura", "El archivo supera el límite de 20 MB.", {
      focus: get("file-select"), action: "Volver a la carga",
    });
    return;
  }
  lastExample = "";
  flowId = crypto.randomUUID();
  draw();
  return perform(async () => {
    const status = get("read-status");
    status.hidden = false;
    status.textContent = "Leyendo el documento…";
    get("file-name").textContent = upload.name;
    baseline.value = "";
    ocr.value = "";
    showCuits([]);
    const form = new FormData();
    form.set("file", upload);
    try {
      const data = await call("/api/document", { method: "POST", headers: { "X-FEX-Flow-ID": flowId }, body: form });
      ocr.value = data.documentText;
      showCuits(data.candidates, data.issuerMissing);
      status.textContent = data.method + (data.issuerMissing
        ? " · No identifiqué el CUIT del emisor. Confirmalo con el comprobante."
        : " · Revisá el texto y el CUIT.");
      if (data.issuerMissing) {
        showDialog("Falta el CUIT del emisor", "Confirmá el CUIT del emisor en el comprobante para poder comparar.", {
          focus: cuit, action: "Identificar emisor",
        });
      }
    } catch (err) {
      status.hidden = true;
      throw err;
    }
  }, { title: "No se pudo cargar la factura", focus: get("file-select"), action: "Volver a la carga" });
}

get("file-select").addEventListener("click", () => file.click());
file.addEventListener("change", () => { readUpload(file.files[0]); file.value = ""; });
const dropzone = get("dropzone");
dropzone.addEventListener("dragover", (event) => {
  event.preventDefault();
  dropzone.classList.add("dragging");
});
dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragging"));
dropzone.addEventListener("drop", (event) => {
  event.preventDefault();
  dropzone.classList.remove("dragging");
  if (!busy) readUpload(event.dataTransfer.files[0]);
});

function runExample(kind) {
  return perform(async () => {
    flowId = crypto.randomUUID();
    const client = exampleClient.value;
    const data = await call("/api/example/" + kind + "?client=" + client, { headers: { "X-FEX-Flow-ID": flowId } });
    lastExample = kind;
    baseline.value = "";
    manual.open = false;
    ocr.value = data.documentText;
    showCuits([data.providerCuit]);
    get("file-name").textContent = "Ejemplo de " + kind;
    get("read-status").hidden = true;
    draw(data);
  });
}

for (const button of exampleButtons) {
  button.addEventListener("click", () => runExample(button.dataset.example));
}
exampleClient.addEventListener("change", () => {
  if (lastExample) runExample(lastExample);
});
for (const input of [ocr, cuit, baseline]) {
  input.addEventListener("input", () => { lastExample = ""; draw(); updateControls(); });
}
manual.addEventListener("toggle", () => {
  if (baseline.value.trim()) draw();
  updateControls();
});

get("compare-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const json = pastedBaseline();
  perform(async () => {
    lastExample = "";
    draw();
    const payload = { documentText: ocr.value, providerCuit: cuit.value };
    if (json) payload.baselineJson = json;
    const status = get("result-status");
    status.textContent = json ? "Aplicando las reglas…" : "Extrayendo con Claude…";
    status.hidden = false;
    try {
      const data = await call("/api/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-FEX-Flow-ID": flowId },
        body: JSON.stringify(payload),
      });
      draw(data);
      if (data.reviewRequired?.length) {
        showDialog("La factura requiere revisión", "Comprobá estos campos antes de usar el resultado.", {
          issues: data.reviewRequired, focus: get("results-title"), action: "Ver comparación",
        });
      }
    } catch (err) {
      status.hidden = true;
      throw err;
    }
  }, {
    title: "No se pudo completar la comparación",
    action: json ? "Editar JSON" : "Volver a la factura",
    focus: json ? baseline : ocr,
  });
});

draw();
updateControls();
call("/api/status").then((data) => {
  liveReady = data.liveReady;
  scope = data.scope;
  const connection = get("connection");
  connection.textContent = liveReady ? "Claude configurado" : "Claude sin configurar";
  connection.classList.toggle("ready", liveReady);
  updateControls();
}).catch(() => { get("connection").textContent = "Servidor sin conexión"; });
