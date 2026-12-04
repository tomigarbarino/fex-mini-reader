from __future__ import annotations

from anthropic import Anthropic

from .claude import query_claude
from .corrections import apply_corrections
from .knowledge import configured_scope, retrieve_rules
from .prompts import build_system_prompt
from .schemas import ExtractedInvoice


def extract_invoice(
    client: Anthropic,
    document_text: str,
    provider_cuit: str,
    client_cuit: str,
) -> ExtractedInvoice:
    """Extract structured fields from one invoice's OCR text.

    Args:
        client: Anthropic client.
        document_text: raw OCR text of the invoice.
        provider_cuit: provider CUIT, resolved earlier in the pipeline.
        client_cuit: fiscal identifier received for compatibility. Account scope
            comes from trusted application context.

    Returns:
        The extracted invoice.
    """
    invoice = extract_baseline_invoice(client, document_text, provider_cuit)
    rules = retrieve_rules(configured_scope(), provider_cuit)
    return apply_corrections(invoice, document_text, provider_cuit, rules)


def extract_baseline_invoice(
    client: Anthropic, document_text: str, provider_cuit: str
) -> ExtractedInvoice:
    """Read the document once and validate the unmodified model response."""
    system_msg = build_system_prompt()
    user_msg = f"Provider CUIT: {provider_cuit}\n\nOCR TEXT:\n{document_text}"

    raw, _latency_s = query_claude(client, system_msg, user_msg)
    return ExtractedInvoice.model_validate_json(raw)
