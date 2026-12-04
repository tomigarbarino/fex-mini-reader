from __future__ import annotations

import argparse
import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import UUID, uuid4

from anthropic import APIError
from flask import Flask, g, jsonify, request
from pydantic import ValidationError

from .claude import configured_model, get_client
from .corrections import LearningRules, apply_corrections, normalize_cuit
from .document_ocr import (
    MAX_FILE_SIZE,
    MAX_TEXT_LENGTH,
    DocumentReadError,
    detected_cuits,
    read_document,
)
from .extract import extract_baseline_invoice
from .knowledge import AccountScope, configured_scope, index_approved_inputs, retrieve_rules
from .review_diagnostics import REVIEW_REQUIRED, document_warnings, invoice_warnings
from .review_observability import recent, record
from .schemas import ExtractedInvoice
from .snapshots import load_all_snapshot_pairs

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "held_out.json"
_EXAMPLE_FIELDS = {"nombre": "provider_name", "moneda": "currency"}
_RETIRED_MODEL_IDS = {"claude-sonnet-4-5", "claude-sonnet-4-5-20250929"}
_DEMO_SCOPE = AccountScope("fex-demo", "cliente-a")

app = Flask(__name__, static_folder="review_ui", static_url_path="/ui")
app.config.update(
    MAX_CONTENT_LENGTH=MAX_FILE_SIZE + 64 * 1024,
    TRUSTED_HOSTS=["127.0.0.1", "localhost"],
)


@app.before_request
def start_observation():
    if request.endpoint not in {"document", "compare", "example"}:
        return
    try:
        flow_id = str(UUID(request.headers.get("X-FEX-Flow-ID", "")))
    except ValueError:
        flow_id = str(uuid4())
    g.observation_started = perf_counter()
    g.observation = {
        "flowId": flow_id,
        "action": request.endpoint,
        "stage": "input",
        "mode": "example" if request.endpoint == "example" else None,
        "reason": None,
        "ocrMethod": None,
        "providerInvocations": 0,
        "providerMs": None,
        "ruleState": None,
        "changes": 0,
        "warnings": [],
    }


@app.after_request
def finish_observation(response):
    event = g.get("observation")
    if event is not None:
        event.update(
            status=response.status_code,
            durationMs=round((perf_counter() - g.observation_started) * 1000),
            timestamp=datetime.now(UTC).isoformat(timespec="seconds"),
        )
        if response.status_code >= 400 and not event["reason"]:
            event["reason"] = "unexpected_error"
        try:
            record(event)
        except (OSError, sqlite3.Error):
            app.logger.warning("review-telemetry-unavailable")
        response.headers["X-FEX-Flow-ID"] = event["flowId"]
    return response


def _problem(message: str, code: int, reason: str):
    event = g.get("observation")
    if event is not None:
        event["reason"] = reason
    return jsonify(error=message), code


def _live_setup() -> tuple[str, str]:
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    return api_key, configured_model()


def _can_extract(api_key: str, model: str) -> bool:
    return bool(api_key and model not in _RETIRED_MODEL_IDS)


def _comparison(
    invoice: ExtractedInvoice, document_text: str, provider_cuit: str, rules: LearningRules
) -> dict[str, Any]:
    baseline = invoice.model_dump()
    corrected = apply_corrections(invoice, document_text, provider_cuit, rules).model_dump()
    cuit = normalize_cuit(provider_cuit)
    changes = [field for field in baseline if baseline[field] != corrected[field]]
    coverage = cuit in rules.provider_names or cuit in rules.currencies
    event = g.observation
    if event["ruleState"] is None:
        event["ruleState"] = "applied" if changes else "unchanged" if coverage else "no_rules"
    warnings = invoice_warnings(invoice, document_text, provider_cuit)
    required = [warning for warning in warnings if warning in REVIEW_REQUIRED]
    event.update(stage="result", changes=len(changes), warnings=warnings, reviewRequired=required)
    return {
        "baseline": baseline,
        "corrected": corrected,
        "changedFields": changes,
        "hasRulesForProvider": coverage,
        "diagnostics": warnings,
        "reviewRequired": required,
    }


def _account_rules(provider: str) -> LearningRules:
    g.observation["stage"] = "rules"
    scope = configured_scope()
    if scope is None:
        g.observation["ruleState"] = "unscoped"
        return LearningRules()
    try:
        return retrieve_rules(scope, provider)
    except (OSError, sqlite3.Error, ValidationError):
        g.observation["ruleState"] = "unavailable"
        app.logger.warning("review-knowledge-unavailable")
        return LearningRules()


@app.get("/")
def review_page():
    return app.send_static_file("index.html")


@app.get("/api/status")
def status():
    api_key, model = _live_setup()
    ready = _can_extract(api_key, model)
    scope = configured_scope()
    return jsonify(
        liveReady=ready,
        model=model if ready else None,
        scope={"organizationId": scope.organization_id, "clientId": scope.client_id} if scope else None,
    )


@app.get("/api/observability")
def observability():
    try:
        response = jsonify(recent())
    except (OSError, sqlite3.Error, ValueError):
        return _problem("No se puede leer el registro local.", 503, "telemetry_unavailable")
    response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(413)
def file_too_large(_error):
    return _problem("La carga supera el tamaño permitido.", 413, "payload_too_large")


@app.post("/api/document")
def document():
    upload = request.files.get("file")
    if upload is None:
        return _problem("Elegí una factura para leer.", 400, "file_missing")

    g.observation["stage"] = "ocr"
    try:
        text, method = read_document(upload)
    except DocumentReadError as exc:
        return _problem(str(exc), 422, exc.code)

    warnings = document_warnings(text)
    g.observation.update(ocrMethod=method, warnings=warnings)
    document_data = {"documentText": text, "method": method, "candidates": detected_cuits(text)}
    if "issuer_cuit_missing" in warnings:
        document_data["issuerMissing"] = True
    return jsonify(document_data)


@app.post("/api/compare")
def compare():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _problem("Enviá el texto de la factura y el CUIT del emisor.", 400, "invalid_request")
    text = payload.get("documentText")
    cuit = payload.get("providerCuit")
    baseline_json = payload.get("baselineJson")
    g.observation["mode"] = "manual" if baseline_json is not None else "live"
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_LENGTH:
        return _problem("Ingresá un OCR de entre 1 y 80.000 caracteres.", 400, "invalid_ocr_input")
    provider = normalize_cuit(cuit) if isinstance(cuit, str) else None
    if provider is None:
        return _problem("Ingresá los 11 dígitos del CUIT del emisor.", 400, "invalid_issuer_cuit")

    if baseline_json is not None:
        g.observation["stage"] = "validation"
        if not isinstance(baseline_json, str) or len(baseline_json) > MAX_TEXT_LENGTH:
            return _problem("El JSON de extracción supera el tamaño permitido o tiene un formato inválido.", 400, "invalid_baseline_payload")
        try:
            invoice = ExtractedInvoice.model_validate_json(baseline_json)
        except ValidationError:
            return _problem("El JSON pegado no cumple el esquema de extracción de una factura.", 422, "invalid_baseline_schema")
        result = _comparison(invoice, text, provider, _account_rules(provider))
        return jsonify(mode="manual", **result)

    api_key, model = _live_setup()
    g.observation["stage"] = "provider"
    if not _can_extract(api_key, model):
        return _problem("Para comparar tu factura, iniciá la pantalla con una clave de Anthropic y un modelo activo.", 503, "provider_not_configured")

    provider_started = perf_counter()
    g.observation["providerInvocations"] = 1
    try:
        invoice = extract_baseline_invoice(get_client(api_key), text, provider)
    except APIError as exc:
        app.logger.warning("review-provider-error: %s", type(exc).__name__)
        return _problem("Claude no completó la extracción. Revisá las credenciales, el modelo y la conexión.", 502, "provider_error")
    except (ValidationError, AttributeError, IndexError):
        g.observation["stage"] = "validation"
        return _problem("Claude devolvió una respuesta incompatible con el esquema de factura.", 502, "invalid_provider_schema")
    finally:
        g.observation["providerMs"] = round((perf_counter() - provider_started) * 1000)

    result = _comparison(invoice, text, provider, _account_rules(provider))
    return jsonify(mode="live", model=model, **result)


@app.get("/api/example/<kind>")
def example(kind: str):
    field = _EXAMPLE_FIELDS.get(kind)
    if field is None:
        return jsonify(error="Ese ejemplo no está disponible."), 404

    cases = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
    case = next(item for item in cases if item["baseline"][field] != item["expected"][field])
    text = case["request"]["documentText"]
    cuit = case["request"]["providerCuit"]
    invoice = ExtractedInvoice.model_validate(case["baseline"])
    demo_database = Path(os.getenv("FEX_DEMO_KNOWLEDGE_DB_PATH", str(_FIXTURE_PATH.parents[2] / "var" / "demo-knowledge.sqlite3")))
    pairs = [
        pair.model_copy(update={
            "organization_id": _DEMO_SCOPE.organization_id,
            "client_id": _DEMO_SCOPE.client_id,
            "input_id": f"fixture-{pair.invoice_id}",
        })
        for pair in load_all_snapshot_pairs()
    ]
    index_approved_inputs(pairs, demo_database)
    scope = AccountScope("fex-demo", "cliente-b") if request.args.get("client") == "b" else _DEMO_SCOPE
    rules = retrieve_rules(scope, cuit, demo_database)
    result = _comparison(invoice, text, cuit, rules)
    return jsonify(mode="example", documentText=text, providerCuit=cuit, exampleClient=scope.client_id, **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Comparador local de FEX Mini Reader")
    parser.add_argument("--port", type=int, default=8792)
    args = parser.parse_args()
    app.run(host="127.0.0.1", port=args.port)
