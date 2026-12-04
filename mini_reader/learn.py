from __future__ import annotations

from collections import Counter, defaultdict
from typing import TypedDict

from anthropic import Anthropic

from .corrections import (
    MIN_NAME_OBSERVATIONS,
    Currency,
    CurrencyRule,
    LearningRules,
    ProviderNameRule,
    currency_code,
    explicit_currencies,
    name_alias,
    normalize_cuit,
)
from .snapshots import InvoiceSnapshotData, InvoiceSnapshotPair


class LearningResult(TypedDict):
    invoice_count: int
    corrected_invoice_count: int
    unchanged_invoice_count: int
    conflicting_invoice_count: int
    corrections_by_field: dict[str, int]
    rules: LearningRules


def _reader_fields(snapshot: InvoiceSnapshotData) -> dict[str, object]:
    provider = snapshot.provider
    return {
        "provider_name": provider.provider_name_read if provider else None,
        "provider_cuit": provider.provider_cuit_read if provider else None,
        "invoice_number": snapshot.receipt_number,
        "date": snapshot.issued_date,
        "currency": snapshot.currency,
        "total_amount": snapshot.total_amount,
        "line_items": snapshot.invoice_lines,
    }


def learn_from_corrections(
    client: Anthropic | None,
    pairs: list[InvoiceSnapshotPair],
) -> LearningResult:
    """Derive reusable rules from reviewed invoices and report field-level changes.

    The optional client keeps the original interface. Learning uses no API calls.
    """
    scopes = {(pair.organization_id, pair.client_id) for pair in pairs}
    if len(scopes) > 1 or any(bool(organization) != bool(client) for organization, client in scopes):
        raise ValueError("learn_from_corrections requires pairs from one complete account scope")

    unique_pairs: dict[int, InvoiceSnapshotPair] = {}
    conflicts: set[int] = set()
    for pair in pairs:
        first = unique_pairs.setdefault(pair.invoice_id, pair)
        if first != pair:
            conflicts.add(pair.invoice_id)

    field_changes: Counter[str] = Counter()
    corrected_count = 0
    approved_names: dict[str, set[str]] = defaultdict(set)
    aliases: dict[str, Counter[str]] = defaultdict(Counter)
    currency_transitions: dict[str, Counter[tuple[Currency, Currency]]] = defaultdict(Counter)

    for invoice_id, pair in sorted(unique_pairs.items()):
        if invoice_id in conflicts:
            continue

        before = _reader_fields(pair.v1)
        after = _reader_fields(pair.v2)
        changed_fields = {field for field in before if before[field] != after[field]}
        field_changes.update(changed_fields)
        if changed_fields:
            corrected_count += 1

        old_provider, approved_provider = pair.v1.provider, pair.v2.provider
        if approved_provider is None:
            continue
        cuit = normalize_cuit(approved_provider.provider_cuit_read)
        if cuit is None:
            continue

        approved_name = (approved_provider.provider_name_read or "").strip()
        if approved_name:
            approved_names[cuit].add(approved_name)

        if old_provider is None or normalize_cuit(old_provider.provider_cuit_read) != cuit:
            continue

        old_name = old_provider.provider_name_read or ""
        if "provider_name" in changed_fields and approved_name and old_name.strip():
            aliases[cuit][name_alias(old_name)] += 1

        old_currency = currency_code(pair.v1.currency)
        approved_currency = currency_code(pair.v2.currency)
        if old_currency and approved_currency and old_currency != approved_currency:
            descriptions = "\n".join(line.description or "" for line in pair.v2.invoice_lines)
            if explicit_currencies(descriptions) == {approved_currency}:
                currency_transitions[cuit][old_currency, approved_currency] += 1

    rules = LearningRules()
    for cuit, candidates in sorted(aliases.items()):
        confirmed_aliases = {
            alias: count for alias, count in sorted(candidates.items()) if count >= MIN_NAME_OBSERVATIONS
        }
        if confirmed_aliases and len(approved_names[cuit]) == 1:
            rules.provider_names[cuit] = ProviderNameRule(
                approved_name=next(iter(approved_names[cuit])), alias_counts=confirmed_aliases
            )

    for cuit, transitions in sorted(currency_transitions.items()):
        rules.currencies[cuit] = [
            CurrencyRule(original=original, approved=approved, observations=count)
            for (original, approved), count in sorted(transitions.items())
        ]

    processed_count = len(unique_pairs) - len(conflicts)
    return {
        "invoice_count": processed_count,
        "corrected_invoice_count": corrected_count,
        "unchanged_invoice_count": processed_count - corrected_count,
        "conflicting_invoice_count": len(conflicts),
        "corrections_by_field": dict(sorted(field_changes.items())),
        "rules": rules,
    }
