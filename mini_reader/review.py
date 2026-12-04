from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from anthropic import APIError
from flask import Flask, jsonify, request
from pydantic import ValidationError

from .claude import configured_model, get_client
from .corrections import LearningRules, apply_corrections, load_rules, normalize_cuit
from .document_ocr import (
    MAX_FILE_SIZE,
    MAX_TEXT_LENGTH,
    DocumentReadError,
    detected_cuits,
    read_document,
)
from .extract import extract_baseline_invoice
from .learn import learn_from_corrections
from .schemas import ExtractedInvoice
from .snapshots import load_all_snapshot_pairs

_FIXTURE_PATH = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "held_out.json"
_EXAMPLE_FIELDS = {"nombre": "provider_name", "moneda": "currency"}
_RETIRED_MODEL_IDS = {"claude-sonnet-4-5", "claude-sonnet-4-5-20250929"}

app = Flask(__name__, static_folder="review_ui", static_url_path="/ui")
app.config.update(
    MAX_CONTENT_LENGTH=MAX_FILE_SIZE + 64 * 1024,
    TRUSTED_HOSTS=["127.0.0.1", "localhost"],
)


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
    return {
        "baseline": baseline,
        "corrected": corrected,
        "changedFields": [field for field in baseline if baseline[field] != corrected[field]],
        "hasRulesForProvider": cuit in rules.provider_names or cuit in rules.currencies,
    }


@app.get("/")
def review_page():
    return app.send_static_file("index.html")


@app.get("/api/status")
def status():
    api_key, model = _live_setup()
    ready = _can_extract(api_key, model)
    rules = load_rules()
    return jsonify(
        liveReady=ready,
        model=model if ready else None,
        hasPublishedRules=bool(rules.provider_names or rules.currencies),
    )


@app.errorhandler(413)
def file_too_large(_error):
    return jsonify(error="El archivo supera el límite de 20 MB."), 413


@app.post("/api/document")
def document():
    upload = request.files.get("file")
    if upload is None:
        return jsonify(error="Elegí una factura para leer."), 400

    try:
        text, method = read_document(upload)
    except DocumentReadError as exc:
        return jsonify(error=str(exc)), 422

    return jsonify(documentText=text, method=method, candidates=detected_cuits(text))


@app.post("/api/compare")
def compare():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Enviá el texto de la factura y el CUIT del emisor."), 400
    text = payload.get("documentText")
    cuit = payload.get("providerCuit")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT_LENGTH:
        return jsonify(error="Ingresá un OCR de entre 1 y 80.000 caracteres."), 400
    provider = normalize_cuit(cuit) if isinstance(cuit, str) else None
    if provider is None:
        return jsonify(error="Ingresá los 11 dígitos del CUIT del emisor."), 400

    baseline_json = payload.get("baselineJson")
    if baseline_json is not None:
        if not isinstance(baseline_json, str) or len(baseline_json) > MAX_TEXT_LENGTH:
            return jsonify(error="El JSON de extracción supera el tamaño permitido o tiene un formato inválido."), 400
        try:
            invoice = ExtractedInvoice.model_validate_json(baseline_json)
        except ValidationError:
            return jsonify(error="El JSON pegado no cumple el esquema de extracción de una factura."), 422
        result = _comparison(invoice, text, provider, load_rules())
        return jsonify(mode="manual", **result)

    api_key, model = _live_setup()
    if not _can_extract(api_key, model):
        return jsonify(error="Para comparar tu factura, iniciá la pantalla con una clave de Anthropic y un modelo activo."), 503

    try:
        invoice = extract_baseline_invoice(get_client(api_key), text, provider)
    except APIError as exc:
        app.logger.warning("review-provider-error: %s", type(exc).__name__)
        return jsonify(error="Claude no completó la extracción. Revisá las credenciales, el modelo y la conexión."), 502
    except (ValidationError, AttributeError, IndexError):
        return jsonify(error="Claude devolvió una respuesta incompatible con el esquema de factura."), 502

    result = _comparison(invoice, text, provider, load_rules())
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
    rules = learn_from_corrections(None, load_all_snapshot_pairs())["rules"]
    result = _comparison(invoice, text, cuit, rules)
    return jsonify(mode="example", documentText=text, providerCuit=cuit, **result)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Comparador local de FEX Mini Reader")
    parser.add_argument("--port", type=int, default=8792)
    args = parser.parse_args()
    app.run(host="127.0.0.1", port=args.port)
