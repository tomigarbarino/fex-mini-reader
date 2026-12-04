from __future__ import annotations

import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from mini_reader.knowledge import index_approved_inputs
from mini_reader.review import _FIXTURE_PATH, app
from mini_reader.snapshots import load_all_snapshot_pairs


class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.browser = app.test_client()
        cases = json.loads(_FIXTURE_PATH.read_text(encoding="utf-8"))
        self.sample = next(case for case in cases if case["baseline"]["currency"] != case["expected"]["currency"])
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict(os.environ, {
            "ANTHROPIC_API_KEY": "",
            "FEX_ANTHROPIC_MODEL": "",
            "FEX_ORGANIZATION_ID": "review-tests",
            "FEX_CLIENT_ID": "test-client",
            "FEX_KNOWLEDGE_DB_PATH": str(Path(directory.name) / "knowledge.sqlite3"),
            "FEX_DEMO_KNOWLEDGE_DB_PATH": str(Path(directory.name) / "demo.sqlite3"),
        })
        env.start()
        self.addCleanup(env.stop)
        index_approved_inputs([
            pair.model_copy(update={
                "organization_id": "review-tests",
                "client_id": "test-client",
                "input_id": f"test-{pair.invoice_id}",
            })
            for pair in load_all_snapshot_pairs()
        ])

    def test_uploaded_text_and_unique_cuit_candidates(self):
        text = "FACTURA B\nCUIT: 30-70755152-0\nCUIT receptor: 30999119685\nC.U.I.T. 30707551520"
        response = self.browser.post(
            "/api/document",
            data={"file": (io.BytesIO(text.encode()), "factura.txt")},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {
            "documentText": text,
            "method": "TXT",
            "candidates": ["30707551520", "30999119685"],
        })
        invalid = self.browser.post("/api/document", data={"file": (io.BytesIO(b"text"), "factura.zip")})
        self.assertEqual(invalid.status_code, 422)

    def test_demo_and_manual_comparison_work_without_anthropic(self):
        with patch("mini_reader.review.get_client") as provider:
            example = self.browser.get("/api/example/moneda").get_json()
            self.assertEqual(example["mode"], "example")
            self.assertEqual(example["changedFields"], ["currency"])
            self.assertEqual(example["baseline"]["currency"], "ARS")
            self.assertEqual(example["corrected"]["currency"], "USD")

            payload = {**self.sample["request"], "baselineJson": json.dumps(self.sample["baseline"])}
            response = self.browser.post("/api/compare", json=payload)
            self.assertEqual(response.status_code, 200)
            result = response.get_json()
            self.assertEqual(result["mode"], "manual")
            self.assertEqual(result["corrected"], self.sample["expected"])
            self.assertEqual(result["baseline"], self.sample["baseline"])
            provider.assert_not_called()

    def test_live_comparison_uses_only_one_model_response(self):
        output = SimpleNamespace(text=json.dumps(self.sample["baseline"]))
        create_message = Mock(return_value=SimpleNamespace(content=[output]))
        client = SimpleNamespace(messages=SimpleNamespace(create=create_message))
        env = {"ANTHROPIC_API_KEY": "test-only", "FEX_ANTHROPIC_MODEL": "test-model"}
        with (
            patch.dict(os.environ, env),
            patch("mini_reader.review.get_client", return_value=client),
        ):
            response = self.browser.post("/api/compare", json=self.sample["request"])
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["mode"], "live")
        self.assertEqual(result["baseline"], self.sample["baseline"])
        self.assertEqual(result["corrected"], self.sample["expected"])
        create_message.assert_called_once()
        self.assertEqual(create_message.call_args.kwargs["model"], "test-model")

    def test_compare_cannot_switch_accounts_with_the_payload(self):
        payload = {
            **self.sample["request"], "baselineJson": json.dumps(self.sample["baseline"]),
            "organizationId": "review-tests", "clientId": "test-client",
        }
        with patch.dict(os.environ, {"FEX_CLIENT_ID": "another-client"}):
            result = self.browser.post("/api/compare", json=payload).get_json()
        self.assertEqual(result["corrected"], self.sample["baseline"])
        self.assertEqual(result["changedFields"], [])

    def test_live_requires_credentials_and_manual_rejects_invalid_json(self):
        payload = self.sample["request"]
        with patch("mini_reader.review.get_client") as provider:
            self.assertFalse(self.browser.get("/api/status").get_json()["liveReady"])
            self.assertEqual(self.browser.post("/api/compare", json=payload).status_code, 503)
            invalid = self.browser.post("/api/compare", json={**payload, "baselineJson": "{}"})
            self.assertEqual(invalid.status_code, 422)
            provider.assert_not_called()
