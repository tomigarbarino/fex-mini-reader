"""Local telemetry for the invoice comparison workflow."""

from __future__ import annotations

import json
import os
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

_DEFAULT_PATH = Path(__file__).resolve().parents[1] / "var" / "review-observability.sqlite3"
_RETENTION = 1000


def _path() -> Path:
    configured = os.getenv("FEX_OBSERVABILITY_DB_PATH")
    return Path(configured) if configured else _DEFAULT_PATH


def record(event: dict) -> None:
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=1)) as connection, connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS review_events (id INTEGER PRIMARY KEY, metadata TEXT NOT NULL)"
        )
        connection.execute("INSERT INTO review_events (metadata) VALUES (?)", (json.dumps(event),))
        connection.execute("DELETE FROM review_events WHERE id <= last_insert_rowid() - ?", (_RETENTION,))


def recent() -> dict:
    path = _path()
    events = []
    if path.is_file():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as connection:
            events = [
                json.loads(metadata)
                for (metadata,) in connection.execute(
                    "SELECT metadata FROM review_events ORDER BY id DESC LIMIT 100"
                )
            ]

    comparisons = [event for event in events if event["action"] in {"compare", "example"} and event["status"] < 400]
    return {
        "summary": {
            "operations": len(events),
            "errors": sum(event["status"] >= 400 for event in events),
            "corrected": sum(event["ruleState"] == "applied" for event in comparisons),
            "needsReview": sum(bool(event.get("reviewRequired")) for event in comparisons),
            "providerInvocations": sum(event["providerInvocations"] for event in events),
            "byStage": dict(Counter(event["stage"] for event in events)),
            "warnings": dict(Counter(code for event in events for code in event["warnings"])),
        },
        "events": events[:20],
    }
