"""Signals for manual review of input and structured extraction."""

from __future__ import annotations

import math
import re
from datetime import date
from decimal import Decimal, InvalidOperation

from .corrections import explicit_currencies, normalize_cuit
from .document_ocr import detected_cuits
from .schemas import ExtractedInvoice

_MISSING_ISSUER = re.compile(r"\bCUIT\s+(?:del\s+)?emisor\s*[:#]?\s*(?:[-—]+|s/d|sin dato|no informado)", re.IGNORECASE)
_TOTAL = re.compile(
    r"^\s*(?:importe\s+)?total(?:\s+a\s+pagar)?\s*:?[\t ]*"
    r"(?:(?:ARS|USD|EUR|US\$|U\$S|[$€])[\t ]*)?([\d][\d.,]*)",
    re.IGNORECASE | re.MULTILINE,
)
REVIEW_REQUIRED = frozenset({
    "invalid_issue_date",
    "provider_cuit_mismatch",
    "extracted_total_missing",
    "conflicting_printed_totals",
    "non_finite_amount",
})


def _total_amounts(text: str) -> set[Decimal]:
    amounts = set()
    for value in _TOTAL.findall(text):
        number = value.rstrip(".,")
        if "," in number:
            number = number.replace(".", "").replace(",", ".")
        elif number.count(".") > 1 or ("." in number and len(number.rsplit(".", 1)[-1]) == 3):
            number = number.replace(".", "")
        try:
            amounts.add(Decimal(number))
        except InvalidOperation:
            continue
    return amounts


def document_warnings(text: str) -> list[str]:
    warnings = []
    if not detected_cuits(text) or _MISSING_ISSUER.search(text):
        warnings.append("issuer_cuit_missing")
    markers = explicit_currencies(text)
    if not markers and "$" in text:
        warnings.append("currency_ambiguous")
    elif len(markers) > 1:
        warnings.append("multiple_currency_markers")
    totals = _total_amounts(text)
    if not totals:
        warnings.append("total_missing_in_document")
    elif len(totals) > 1:
        warnings.append("conflicting_printed_totals")
    return warnings


def invoice_warnings(invoice: ExtractedInvoice, text: str, provider: str) -> list[str]:
    warnings = document_warnings(text)
    try:
        if date.fromisoformat(invoice.date).isoformat() != invoice.date:
            warnings.append("invalid_issue_date")
    except ValueError:
        warnings.append("invalid_issue_date")
    if normalize_cuit(invoice.provider_cuit) != provider:
        warnings.append("provider_cuit_mismatch")
    if invoice.total_amount is None:
        warnings.append("extracted_total_missing")
    elif not math.isfinite(invoice.total_amount):
        warnings.append("non_finite_amount")
    else:
        amounts = _total_amounts(text)
        if len(amounts) == 1 and abs(Decimal(str(invoice.total_amount)) - next(iter(amounts))) > Decimal("0.01"):
            warnings.append("total_differs_from_document")
    for line in invoice.line_items:
        values = (line.quantity, line.unit_price, line.amount)
        if all(value is not None for value in values):
            if not all(math.isfinite(value) for value in values):
                warnings.append("non_finite_amount")
            elif not math.isclose(line.quantity * line.unit_price, line.amount, rel_tol=0, abs_tol=0.02):
                warnings.append("line_arithmetic_mismatch")
    return list(dict.fromkeys(warnings))
