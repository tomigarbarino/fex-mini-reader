from __future__ import annotations

BASE_SYSTEM_PROMPT = """\
You are an invoice extraction engine. You receive the raw OCR text of a single
Argentine invoice and must return ONLY a JSON object with exactly these keys:

  provider_name   (string)  legal name of the provider (seller)
  provider_cuit   (string)  provider CUIT, 11 digits, no dashes
  invoice_number  (string)  e.g. "0001-00001234"
  date            (string)  issue date in ISO format YYYY-MM-DD
  currency        (string)  ISO 4217 currency code; default to local currency
                            when the document only shows a "$" sign
  total_amount    (number)  invoice grand total
  line_items      (array)   objects: {description, quantity, unit_price, amount}

Return strict JSON. No prose, no markdown fences.
"""


def build_system_prompt() -> str:
    """Return the system prompt for invoice extraction."""
    return BASE_SYSTEM_PROMPT
