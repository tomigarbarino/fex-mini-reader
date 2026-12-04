import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mini_reader.review import app


class ReviewObservabilityTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        env = patch.dict(os.environ, {
            "FEX_OBSERVABILITY_DB_PATH": str(Path(temporary.name) / "observations.sqlite3"),
            "FEX_ORGANIZATION_ID": "",
            "FEX_CLIENT_ID": "",
        })
        env.start()
        self.addCleanup(env.stop)
        self.browser = app.test_client()
        self.trace = {"X-FEX-Flow-ID": "eb836fc8-564f-44d6-90b7-0df920747adb"}

    def test_upload_and_schema_failure_share_trace_without_storing_source(self):
        marker = "texto sintético de control confidencial"
        cuit = "30707551520"
        upload = self.browser.post(
            "/api/document",
            data={"file": (io.BytesIO(f"{marker}\nCUIT: {cuit}".encode()), "factura-sensible.txt")},
            headers=self.trace,
        )
        self.assertEqual(upload.status_code, 200)
        invalid = self.browser.post("/api/compare", headers=self.trace, json={
            "documentText": marker, "providerCuit": cuit, "baselineJson": "{}",
        })
        self.assertEqual(invalid.status_code, 422)
        view = self.browser.get("/api/observability").get_json()
        self.assertEqual(view["summary"]["operations"], 2)
        self.assertEqual(view["summary"]["errors"], 1)
        self.assertEqual(view["summary"]["providerInvocations"], 0)
        latest, first = view["events"]
        self.assertEqual(latest["flowId"], first["flowId"])
        self.assertEqual(latest["reason"], "invalid_baseline_schema")
        self.assertEqual(first["ocrMethod"], "TXT")
        persisted = json.dumps(view, ensure_ascii=False)
        for value in (marker, cuit, "factura-sensible.txt"):
            self.assertNotIn(value, persisted)

    def test_semantic_warnings_preserve_and_describe_structured_result(self):
        cuit = "30707551520"
        invoice = {
            "provider_name": "Demo", "provider_cuit": "30000000007", "invoice_number": "0004-09920101",
            "date": "2026-02-31", "currency": "ARS", "total_amount": 1300,
            "line_items": [{"description": "Item", "quantity": 2, "unit_price": 50, "amount": 210}],
        }
        response = self.browser.post("/api/compare", headers=self.trace, json={
            "documentText": "Factura\nCUIT: 30-70755152-0\nTotal $ 1.210,00",
            "providerCuit": cuit, "baselineJson": json.dumps(invoice),
        })
        comparison = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(comparison["baseline"], comparison["corrected"])
        self.assertEqual(set(comparison["diagnostics"]), {
            "currency_ambiguous", "invalid_issue_date", "provider_cuit_mismatch",
            "total_differs_from_document", "line_arithmetic_mismatch",
        })
        event = self.browser.get("/api/observability").get_json()["events"][0]
        self.assertEqual(event["ruleState"], "unscoped")
        self.assertEqual(event["stage"], "result")
        self.assertEqual(event["warnings"], comparison["diagnostics"])
        self.assertEqual(comparison["reviewRequired"], ["invalid_issue_date", "provider_cuit_mismatch"])
        self.assertEqual(event["reviewRequired"], comparison["reviewRequired"])

    def test_non_finite_number_is_rejected_before_response_serialization(self):
        invoice = {
            "provider_name": "Demo", "provider_cuit": "30707551520", "invoice_number": "0004-09920101",
            "date": "2026-12-04", "currency": "ARS", "total_amount": float("nan"),
        }
        response = self.browser.post("/api/compare", headers=self.trace, json={
            "documentText": "Factura\nCUIT: 30-70755152-0\nTotal ARS 1.210,00",
            "providerCuit": "30707551520", "baselineJson": json.dumps(invoice),
        })
        self.assertEqual(response.status_code, 422)
        event = self.browser.get("/api/observability").get_json()["events"][0]
        self.assertEqual(event["reason"], "invalid_baseline_schema")
