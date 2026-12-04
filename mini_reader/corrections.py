from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal, cast

from pydantic import BaseModel, Field, ValidationError

from .schemas import ExtractedInvoice

logger = logging.getLogger(__name__)
_DEFAULT_PATH = Path(__file__).resolve().parents[1] / "var" / "learning-rules.json"
_CUIT = re.compile(r"(?:[0-9]{11}|[0-9]{2}-[0-9]{8}-[0-9])")
# Disallow adjacent letters while allowing invoices that write USD100 or US$100.
_CURRENCY_MARKER = re.compile(
    r"(?<!\w)(?:ARS|USD|EUR|US\$|U\$S)(?![^\W\d])|€",
    re.IGNORECASE,
)
_INVOICE_CURRENCY_LINE = re.compile(r"^\s*(?:moneda|(?:importe\s+)?total)\b", re.IGNORECASE)
MIN_NAME_OBSERVATIONS = 2

Currency = Literal["ARS", "USD", "EUR"]
_CURRENCY_CODES = frozenset({"ARS", "USD", "EUR"})
_CURRENCY_SYMBOLS = {"US$": "USD", "U$S": "USD", "€": "EUR"}


class ProviderNameRule(BaseModel):
    approved_name: str
    alias_counts: dict[str, int]


class CurrencyRule(BaseModel):
    original: Currency
    approved: Currency
    observations: int


class LearningRules(BaseModel):
    version: Literal[1] = 1
    provider_names: dict[str, ProviderNameRule] = Field(default_factory=dict)
    currencies: dict[str, list[CurrencyRule]] = Field(default_factory=dict)


def normalize_cuit(value: str | None) -> str | None:
    if not value:
        return None
    candidate = value.strip()
    return candidate.replace("-", "") if _CUIT.fullmatch(candidate) else None


def name_alias(value: str) -> str:
    return " ".join(value.split()).casefold()


def currency_code(value: str | None) -> Currency | None:
    if value is None:
        return None
    candidate = value.strip().upper()
    return cast(Currency, candidate) if candidate in _CURRENCY_CODES else None


def explicit_currencies(text: str) -> set[str]:
    markers = (match.group().upper() for match in _CURRENCY_MARKER.finditer(text))
    return {_CURRENCY_SYMBOLS.get(marker, marker) for marker in markers}


def _invoice_currency(document_text: str) -> str | None:
    currencies = explicit_currencies(document_text)
    if len(currencies) != 1:
        return None
    for line in document_text.splitlines():
        if _INVOICE_CURRENCY_LINE.match(line) and explicit_currencies(line):
            return next(iter(currencies))
    return None


def _rules_path() -> Path:
    configured = os.getenv("FEX_LEARNING_RULES_PATH")
    return Path(configured) if configured else _DEFAULT_PATH


def save_rules(rules: LearningRules) -> None:
    path = _rules_path()
    content = rules.model_dump_json(indent=2) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_rules() -> LearningRules:
    try:
        return LearningRules.model_validate_json(_rules_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return LearningRules()
    except (OSError, UnicodeError, ValidationError):
        logger.warning("learning-rules-unavailable", exc_info=True)
        return LearningRules()


def apply_corrections(
    invoice: ExtractedInvoice,
    document_text: str,
    provider_cuit: str,
    rules: LearningRules,
) -> ExtractedInvoice:
    cuit = normalize_cuit(provider_cuit)
    if cuit is None or cuit != normalize_cuit(invoice.provider_cuit):
        return invoice

    changes: dict[str, str] = {}
    name_rule = rules.provider_names.get(cuit)
    if name_rule and invoice.provider_name != name_rule.approved_name:
        observations = name_rule.alias_counts.get(name_alias(invoice.provider_name), 0)
        if observations >= MIN_NAME_OBSERVATIONS:
            changes["provider_name"] = name_rule.approved_name

    currency_rules = rules.currencies.get(cuit, [])
    if currency_rules:
        current_currency = currency_code(invoice.currency)
        document_currency = _invoice_currency(document_text)
        for rule in currency_rules:
            if rule.original == current_currency and rule.approved == document_currency:
                changes["currency"] = rule.approved
                break

    if changes:
        logger.info("learned-corrections-applied", extra={"fields": sorted(changes)})
        return invoice.model_copy(update=changes)
    return invoice
