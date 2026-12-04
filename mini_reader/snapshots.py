from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field

# =============================================================================
# Invoice snapshots
#
# Simplified slice of backend-fex's app/internal/domain/models/invoice_snapshot.py.
#
# In prod, every invoice accumulates a HISTORY of snapshots — one immutable row
# per version in the `invoice_snapshots` table. Two versions matter here:
#
#   version 1  -> the invoice exactly as the READER extracted it (AI output).
#   version 2  -> the invoice after the USER reviewed, corrected and approved it.
#
# The field-level diff between v1 and v2 IS the user's correction. The fields
# below map 1:1 to what the reader emits (see schemas.ExtractedInvoice):
#
#   ExtractedInvoice.provider_name  -> provider.provider_name_read
#   ExtractedInvoice.provider_cuit  -> provider.provider_cuit_read
#   ExtractedInvoice.invoice_number -> receipt_number
#   ExtractedInvoice.date           -> issued_date
#   ExtractedInvoice.currency       -> currency
#   ExtractedInvoice.total_amount   -> total_amount
#   ExtractedInvoice.line_items[]   -> invoice_lines[]
# =============================================================================


class InvoiceSnapshotProvider(BaseModel):
    """Snapshot of the provider as resolved on the invoice."""

    provider_cuit_read: str | None = None  # CUIT as the reader saw it, 11 digits
    provider_name_read: str | None = None  # provider legal name as the reader saw it
    provider_id: int | None = None  # resolved app provider id (None until matched)

    model_config = ConfigDict(from_attributes=True)


class InvoiceSnapshotLine(BaseModel):
    """Snapshot of a single invoice line."""

    description: str | None = None
    quantity: float | None = None
    unit_price: float | None = None
    net_total_price: float | None = None

    model_config = ConfigDict(from_attributes=True)


class InvoiceSnapshotData(BaseModel):
    """Full business content of an invoice captured at one moment in time.

    This is the JSON stored in `invoice_snapshots.snapshot`. The real model in
    backend-fex carries ~40 header fields, per-tax lines and categorizations;
    this slice keeps only the fields the reader produces, which are the ones a
    correction can teach the reader to get right next time.
    """

    # Header
    receipt_number: str | None = None  # e.g. "0001-00001234"
    issued_date: date | None = None
    currency: str | None = None  # ISO 4217, "ARS" | "USD" | "EUR"
    total_amount: float | None = None

    # Provider
    provider: InvoiceSnapshotProvider | None = None

    # Detail
    invoice_lines: list[InvoiceSnapshotLine] = Field(default_factory=list)

    model_config = ConfigDict(from_attributes=True)


class InvoiceSnapshot(BaseModel):
    """One immutable row of the `invoice_snapshots` table."""

    invoice_id: int
    version: int
    snapshot: InvoiceSnapshotData


class InvoiceSnapshotPair(BaseModel):
    """The two snapshots that bracket one invoice's review.

    `v1` is the reader's raw extraction; `v2` is the user-approved final state.
    Diff them to recover what the user corrected.
    """

    invoice_id: int
    organization_id: str | None = None
    client_id: str | None = None
    input_id: str | None = None
    v1: InvoiceSnapshotData  # version 1 — reader output
    v2: InvoiceSnapshotData  # version 2 — after user correction + approval


def load_all_snapshot_pairs() -> list[InvoiceSnapshotPair]:
    """Load the v1 (reader) and v2 (post-correction) snapshot of every invoice.

    Border — already resolved. In prod this reads the `invoice_snapshots` table,
    roughly:

        SELECT invoice_id, version, snapshot
        FROM invoice_snapshots
        WHERE version IN (1, 2)
        ORDER BY invoice_id, version;

    grouped into (v1, v2) per invoice_id. Here it returns an in-memory sample so
    you can run the loop without a DB — treat it as a black box and mock/extend
    it as your design needs.
    """
    return _SAMPLE_SNAPSHOT_PAIRS


def _pair(
    invoice_id: int,
    v1: InvoiceSnapshotData,
    v2: InvoiceSnapshotData,
) -> InvoiceSnapshotPair:
    return InvoiceSnapshotPair(invoice_id=invoice_id, v1=v1, v2=v2)


# A small, realistic sample. Note the mix on purpose:
#   - invoices 1001 & 1002: same provider, the same name correction twice
#     (per-provider signal you could trust).
#   - invoice 1003: a different provider, a currency the reader defaulted wrong.
#   - invoice 1004: v1 == v2, the user changed nothing (NOT every pair is a
#     correction — the loop must skip these).
_SAMPLE_SNAPSHOT_PAIRS: list[InvoiceSnapshotPair] = [
    _pair(
        1001,
        InvoiceSnapshotData(
            receipt_number="0003-00012845",
            issued_date=date(2026, 3, 4),
            currency="ARS",
            total_amount=145200.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30546741253",
                provider_name_read="TELECOM ARGENTINA S A",
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Abono servicio internet marzo",
                    quantity=1.0,
                    unit_price=120000.0,
                    net_total_price=120000.0,
                ),
            ],
        ),
        InvoiceSnapshotData(
            receipt_number="0003-00012845",
            issued_date=date(2026, 3, 4),
            currency="ARS",
            total_amount=145200.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30546741253",
                provider_name_read="Telecom Argentina S.A.",
                provider_id=87,
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Abono servicio internet marzo",
                    quantity=1.0,
                    unit_price=120000.0,
                    net_total_price=120000.0,
                ),
            ],
        ),
    ),
    _pair(
        1002,
        InvoiceSnapshotData(
            receipt_number="0003-00013001",
            issued_date=date(2026, 4, 2),
            currency="ARS",
            total_amount=145200.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30546741253",
                provider_name_read="TELECOM ARGENTINA S A",
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Abono servicio internet abril",
                    quantity=1.0,
                    unit_price=120000.0,
                    net_total_price=120000.0,
                ),
            ],
        ),
        InvoiceSnapshotData(
            receipt_number="0003-00013001",
            issued_date=date(2026, 4, 2),
            currency="ARS",
            total_amount=145200.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30546741253",
                provider_name_read="Telecom Argentina S.A.",
                provider_id=87,
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Abono servicio internet abril",
                    quantity=1.0,
                    unit_price=120000.0,
                    net_total_price=120000.0,
                ),
            ],
        ),
    ),
    _pair(
        1003,
        InvoiceSnapshotData(
            receipt_number="0001-00000472",
            issued_date=date(2026, 4, 11),
            currency="ARS",  # reader defaulted "$" to local currency
            total_amount=3400.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30707551520",
                provider_name_read="Globant S.A.",
                provider_id=42,
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Software licensing - USD",
                    quantity=1.0,
                    unit_price=3400.0,
                    net_total_price=3400.0,
                ),
            ],
        ),
        InvoiceSnapshotData(
            receipt_number="0001-00000472",
            issued_date=date(2026, 4, 11),
            currency="USD",  # user fixed the currency
            total_amount=3400.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30707551520",
                provider_name_read="Globant S.A.",
                provider_id=42,
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Software licensing - USD",
                    quantity=1.0,
                    unit_price=3400.0,
                    net_total_price=3400.0,
                ),
            ],
        ),
    ),
    _pair(
        1004,
        InvoiceSnapshotData(
            receipt_number="0005-00088120",
            issued_date=date(2026, 4, 15),
            currency="ARS",
            total_amount=52000.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30500011256",
                provider_name_read="Distribuidora del Sur S.R.L.",
                provider_id=13,
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Resma A4 x10",
                    quantity=10.0,
                    unit_price=5200.0,
                    net_total_price=52000.0,
                ),
            ],
        ),
        InvoiceSnapshotData(
            receipt_number="0005-00088120",
            issued_date=date(2026, 4, 15),
            currency="ARS",
            total_amount=52000.0,
            provider=InvoiceSnapshotProvider(
                provider_cuit_read="30500011256",
                provider_name_read="Distribuidora del Sur S.R.L.",
                provider_id=13,
            ),
            invoice_lines=[
                InvoiceSnapshotLine(
                    description="Resma A4 x10",
                    quantity=10.0,
                    unit_price=5200.0,
                    net_total_price=52000.0,
                ),
            ],
        ),
    ),
]
