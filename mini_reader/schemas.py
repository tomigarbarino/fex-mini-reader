from __future__ import annotations

from pydantic import BaseModel, ConfigDict

FloatOrNone = float | None


class LineItem(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    description: str
    quantity: FloatOrNone
    unit_price: FloatOrNone
    amount: FloatOrNone


class ExtractedInvoice(BaseModel):
    """Structured output of one document extraction."""

    model_config = ConfigDict(allow_inf_nan=False)

    provider_name: str
    provider_cuit: str
    invoice_number: str
    date: str  # ISO-8601, "YYYY-MM-DD"
    currency: str  # ISO 4217, e.g. "ARS" | "USD" | "EUR"
    total_amount: FloatOrNone
    line_items: list[LineItem] = []
