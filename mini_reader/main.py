from __future__ import annotations

import logging
import os
import sqlite3
from http import HTTPStatus
from typing import Any

import functions_framework

from .claude import get_client
from .corrections import save_rules
from .extract import extract_invoice
from .knowledge import index_approved_inputs
from .learn import learn_from_corrections
from .snapshots import load_all_snapshot_pairs

logger = logging.getLogger("reading_service")


@functions_framework.http
def process_purchase_document(request: Any) -> tuple[dict[str, Any], int]:
    """Run the extraction pipeline for a single document and return the result."""
    if request.method == "GET" and request.path == "/health":
        return {"status": "ok"}, HTTPStatus.OK

    inputs = process_request_inputs(request)
    if inputs["error"]:
        return {"errorMsg": inputs["error"]}, HTTPStatus.OK

    try:
        client = get_client(os.environ["ANTHROPIC_API_KEY"])
        invoice = extract_invoice(
            client,
            document_text=inputs["document_text"],
            provider_cuit=inputs["provider_cuit"],
            client_cuit=inputs["client_cuit"],
        )
        logger.info("reading-finished", extra={"read_attempt_id": inputs["read_attempt_id"]})
        return invoice.model_dump(), HTTPStatus.OK
    except Exception as exc:
        # Return an errorMsg payload rather than a 5xx.
        logger.exception("reading-failed", extra={"read_attempt_id": inputs["read_attempt_id"]})
        return {"errorMsg": str(exc)}, HTTPStatus.OK


@functions_framework.http
def improve_extraction_from_corrections(request: Any) -> tuple[dict[str, Any], int]:
    """Publish rules from all approved snapshots and return aggregate counts."""
    if request.method == "GET" and request.path == "/health":
        return {"status": "ok"}, HTTPStatus.OK
    if request.method != "POST" or request.path == "/health":
        return {"errorMsg": "learning requires POST"}, HTTPStatus.METHOD_NOT_ALLOWED

    pairs = load_all_snapshot_pairs()
    fixture_pairs = [
        pair for pair in pairs if not (pair.organization_id or pair.client_id or pair.input_id)
    ]
    result = learn_from_corrections(None, fixture_pairs)
    rules = result["rules"]
    try:
        knowledge = index_approved_inputs(pairs)
        save_rules(rules)
    except (OSError, sqlite3.Error):
        logger.exception("learning-publication-failed")
        return {"errorMsg": "could not publish learning rules"}, HTTPStatus.SERVICE_UNAVAILABLE

    counts = {key: value for key, value in result.items() if key != "rules"}
    rule_counts = {
        "provider_name": sum(len(rule.alias_counts) for rule in rules.provider_names.values()),
        "currency": sum(len(transitions) for transitions in rules.currencies.values()),
    }
    logger.info("learning-job-finished", extra={"counts": counts, "rule_counts": rule_counts})
    return {"status": "ok", **counts, "rules_published": rule_counts, "knowledge": knowledge}, HTTPStatus.OK


def process_request_inputs(request: Any) -> dict[str, Any]:
    """Parse and validate the incoming request payload.

    The provider/client CUITs and the OCR text are resolved upstream (QR / AFIP
    lookup and OCR respectively); here they arrive on the request.
    """
    request_json = request.get_json(silent=True)
    if not request_json:
        return {"read_attempt_id": None, "error": "no request body"}
    if not isinstance(request_json, dict):
        return {"read_attempt_id": None, "error": "request body must be an object"}

    inputs: dict[str, Any] = {
        "read_attempt_id": request_json.get("readAttemptId"),
        "document_text": request_json.get("documentText", ""),  # OCR done upstream
        "provider_cuit": request_json.get("providerCuit", ""),  # resolved upstream
        "client_cuit": request_json.get("clientCuit", ""),
        "error": "",
    }
    if not isinstance(inputs["document_text"], str):
        inputs["error"] = "document text must be a string"
    elif not inputs["document_text"].strip():
        inputs["error"] = "empty document text"
    elif not isinstance(inputs["provider_cuit"], str):
        inputs["error"] = "provider CUIT must be a string"
    return inputs
