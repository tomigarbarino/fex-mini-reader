(() => {
  const panel = document.getElementById("telemetry");
  const message = document.getElementById("telemetry-summary");
  const rows = document.getElementById("telemetry-rows");
  const issueList = document.getElementById("diagnostics");
  const labels = {
    ...reviewLabels,
    issuer_cuit_missing: "CUIT del emisor no identificado",
    currency_ambiguous: "Símbolo de moneda ambiguo",
    multiple_currency_markers: "Varias monedas en el OCR",
    total_missing_in_document: "Total no detectado en el OCR",
    total_differs_from_document: "Total distinto del comprobante",
    line_arithmetic_mismatch: "Revisá cantidad, precio e importe de línea",
    invalid_issuer_cuit: "Falta un CUIT válido del emisor",
    provider_not_configured: "Claude sin configurar",
    provider_error: "No respondió el proveedor",
    invalid_provider_schema: "Respuesta de Claude incompatible",
    invalid_baseline_schema: "JSON basal incompatible",
    unsupported_file: "Formato de archivo no admitido",
    document_unreadable: "Archivo ilegible",
    ocr_empty: "OCR sin texto",
    unscoped: "Sin cuenta activa",
    no_rules: "Sin reglas para el CUIT",
    unavailable: "Índice no disponible",
    applied: "Regla aplicada",
    unchanged: "Sin cambios",
  };
  const stages = { input: "Entrada", ocr: "Carga / OCR", provider: "Claude", validation: "Validación", result: "Comparación" };
  const modes = { example: "Ejemplo", manual: "JSON manual", live: "Claude" };
  const describe = (code) => labels[code] || code;

  document.addEventListener("fex:diagnostics", (event) => {
    issueList.replaceChildren(...event.detail.map((code) => {
      const item = document.createElement("li");
      item.textContent = describe(code);
      return item;
    }));
    issueList.hidden = !event.detail.length;
  });

  async function refresh() {
    try {
      const response = await fetch("/api/observability", { cache: "no-store" });
      if (!response.ok) throw new Error();
      const { summary, events } = await response.json();
      message.textContent = summary.operations
        ? "Últimas " + summary.operations + " operaciones · " + summary.errors + " fallos · "
            + summary.providerInvocations + " invocaciones a Claude · " + summary.corrected + " con correcciones · "
            + summary.needsReview + " requieren revisión"
        : "Todavía no hay operaciones registradas.";
      rows.replaceChildren(...events.map((event) => {
        const row = document.createElement("tr");
        const cells = [
          event.flowId.slice(0, 8),
          (stages[event.stage] || event.stage) + (event.mode ? " · " + modes[event.mode] : ""),
          [event.status, event.reviewRequired?.length ? "Requiere revisión" : "",
            describe(event.reason || event.ruleState || event.ocrMethod)].filter(Boolean).join(" · "),
          event.durationMs + " ms" + (event.providerMs == null ? "" : " · Claude " + event.providerMs + " ms"),
          event.warnings.map(describe).join(" · ") || "—",
        ];
        for (const value of cells) {
          const cell = document.createElement("td");
          cell.textContent = value;
          row.append(cell);
        }
        return row;
      }));
    } catch {
      message.textContent = "No pude cargar el registro local.";
    }
  }

  document.getElementById("telemetry-refresh").addEventListener("click", refresh);
  panel.addEventListener("toggle", () => { if (panel.open) refresh(); });
  document.addEventListener("fex:operation", () => { if (panel.open) refresh(); });
})();
