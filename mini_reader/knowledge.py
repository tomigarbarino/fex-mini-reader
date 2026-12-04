"""Local account-scoped index of approved invoice corrections."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from .corrections import LearningRules, explicit_currencies, normalize_cuit
from .learn import learn_from_corrections
from .snapshots import InvoiceSnapshotData, InvoiceSnapshotLine, InvoiceSnapshotPair

_DEFAULT_PATH = Path(__file__).resolve().parents[1] / "var" / "knowledge.sqlite3"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS correction_inputs (
    organization_id TEXT NOT NULL,
    client_id TEXT NOT NULL,
    input_id TEXT NOT NULL,
    provider_cuit TEXT NOT NULL,
    evidence TEXT NOT NULL,
    PRIMARY KEY (organization_id, client_id, input_id)
);
CREATE INDEX IF NOT EXISTS correction_inputs_by_provider
ON correction_inputs (organization_id, client_id, provider_cuit);
"""


@dataclass(frozen=True)
class AccountScope:
    organization_id: str
    client_id: str


def configured_scope() -> AccountScope | None:
    organization = os.getenv("FEX_ORGANIZATION_ID", "").strip()
    client = os.getenv("FEX_CLIENT_ID", "").strip()
    return AccountScope(organization, client) if organization and client else None


def _database_path() -> Path:
    configured = os.getenv("FEX_KNOWLEDGE_DB_PATH")
    return Path(configured) if configured else _DEFAULT_PATH


def _project(snapshot: InvoiceSnapshotData) -> InvoiceSnapshotData:
    descriptions = "\n".join(line.description or "" for line in snapshot.invoice_lines)
    currencies = explicit_currencies(descriptions)
    provider = snapshot.provider
    return InvoiceSnapshotData(
        provider=provider.model_copy(update={"provider_id": None}) if provider else None,
        currency=snapshot.currency,
        invoice_lines=[InvoiceSnapshotLine(description=" ".join(sorted(currencies)))] if currencies else [],
    )


def index_approved_inputs(
    pairs: list[InvoiceSnapshotPair], database: Path | None = None
) -> dict[str, int]:
    records = []
    missing_scope = 0
    invalid_provider = 0
    for pair in pairs:
        organization = (pair.organization_id or "").strip()
        client = (pair.client_id or "").strip()
        input_id = (pair.input_id or "").strip()
        if not organization or not client or not input_id:
            missing_scope += 1
            continue
        provider = pair.v2.provider
        cuit = normalize_cuit(provider.provider_cuit_read) if provider else None
        if not cuit:
            invalid_provider += 1
            continue
        evidence = pair.model_copy(
            update={"v1": _project(pair.v1), "v2": _project(pair.v2)}
        ).model_dump_json(exclude={"organization_id", "client_id", "input_id"})
        records.append((organization, client, input_id, cuit, evidence))

    database = database or _database_path()
    if records:
        database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(database)) as connection, connection:
            connection.executescript(_SCHEMA)
            connection.executemany(
                """
                INSERT INTO correction_inputs
                    (organization_id, client_id, input_id, provider_cuit, evidence)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT (organization_id, client_id, input_id) DO UPDATE
                SET provider_cuit = excluded.provider_cuit, evidence = excluded.evidence
                """,
                records,
            )
    return {
        "processedInputs": len(records),
        "missingScope": missing_scope,
        "invalidProvider": invalid_provider,
    }


def retrieve_rules(
    scope: AccountScope | None, provider_cuit: str, database: Path | None = None
) -> LearningRules:
    cuit = normalize_cuit(provider_cuit)
    database = database or _database_path()
    if not scope or not cuit or not database.is_file():
        return LearningRules()
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        rows = connection.execute(
            """
            SELECT evidence FROM correction_inputs
            WHERE organization_id = ? AND client_id = ? AND provider_cuit = ?
            ORDER BY input_id
            """,
            (scope.organization_id, scope.client_id, cuit),
        ).fetchall()
    return learn_from_corrections(
        None, [InvoiceSnapshotPair.model_validate_json(evidence) for (evidence,) in rows]
    )["rules"]
