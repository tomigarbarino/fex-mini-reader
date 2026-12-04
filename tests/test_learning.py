from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from functions_framework import create_app

from mini_reader.corrections import LearningRules, apply_corrections, load_rules, save_rules
from mini_reader.learn import learn_from_corrections
from mini_reader.schemas import ExtractedInvoice
from mini_reader.snapshots import load_all_snapshot_pairs

PROJECT = Path(__file__).resolve().parents[1]
FIXTURE = Path(__file__).parent / "fixtures" / "held_out.json"
TARGET_FIELDS = ("provider_name", "currency")


class LearningTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.rules_path = Path(directory.name) / "state" / "rules.json"
        env = patch.dict(os.environ, {
            "FEX_LEARNING_RULES_PATH": str(self.rules_path),
            "FEX_KNOWLEDGE_DB_PATH": str(self.rules_path.with_suffix(".sqlite3")),
            "FEX_ORGANIZATION_ID": "test-org",
            "FEX_CLIENT_ID": "test-client",
        })
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("ANTHROPIC_API_KEY", None)
        self.pairs = load_all_snapshot_pairs()

    def test_learning_counts_and_repeated_evidence(self):
        result = learn_from_corrections(None, self.pairs)
        self.assertEqual(result["invoice_count"], 4)
        self.assertEqual(result["corrected_invoice_count"], 3)
        self.assertEqual(result["unchanged_invoice_count"], 1)
        self.assertEqual(result["corrections_by_field"], {"currency": 1, "provider_name": 2})
        rules = result["rules"]
        self.assertEqual(len(rules.provider_names), 1)
        self.assertEqual(list(next(iter(rules.provider_names.values())).alias_counts.values()), [2])
        self.assertEqual(len(rules.currencies), 1)
        self.assertEqual(next(iter(rules.currencies.values()))[0].observations, 1)

    def test_duplicates_and_conflicting_approvals_do_not_create_name_rules(self):
        first, second = self.pairs[:2]
        duplicates = learn_from_corrections(None, [first, first])
        self.assertEqual(duplicates["invoice_count"], 1)
        self.assertFalse(duplicates["rules"].provider_names)

        other = first.model_copy(deep=True)
        other.v2.provider.provider_name_read = "Otro nombre aprobado"
        conflicts = learn_from_corrections(None, [first, second, other])
        self.assertEqual(conflicts["conflicting_invoice_count"], 1)
        self.assertFalse(conflicts["rules"].provider_names)

        other.invoice_id = 9999
        disagreement = learn_from_corrections(None, [first, second, other])
        self.assertFalse(disagreement["rules"].provider_names)

    def test_currency_needs_evidence_in_reviewed_line_descriptions(self):
        pair = self.pairs[2].model_copy(deep=True)
        pair.v2.invoice_lines = []
        result = learn_from_corrections(None, [pair])
        self.assertEqual(result["corrections_by_field"], {"currency": 1, "line_items": 1})
        self.assertFalse(result["rules"].currencies)

    def test_currency_ignores_payment_instructions_without_invoice_currency(self):
        cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
        currency_case = next(case for case in cases if case["baseline"]["currency"] != case["expected"]["currency"])
        invoice = ExtractedInvoice.model_validate(currency_case["baseline"])
        text = "TOTAL A PAGAR $ 125.000,00\nDatos bancarios: cuenta en USD 10000288."
        rules = learn_from_corrections(None, self.pairs)["rules"]
        self.assertEqual(apply_corrections(invoice, text, invoice.provider_cuit, rules), invoice)

    def test_rules_require_matching_provider_and_old_value(self):
        cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
        name_case = next(case for case in cases if case["baseline"]["provider_name"] != case["expected"]["provider_name"])
        invoice = ExtractedInvoice.model_validate(name_case["baseline"])
        text = name_case["request"]["documentText"]
        rules = learn_from_corrections(None, self.pairs)["rules"]

        self.assertEqual(apply_corrections(invoice, text, "", rules), invoice)
        self.assertEqual(apply_corrections(invoice, text, "30999999999", rules), invoice)
        unrelated_name = invoice.model_copy(update={"provider_name": "Nombre nuevo"})
        self.assertEqual(apply_corrections(unrelated_name, text, invoice.provider_cuit, rules), unrelated_name)

    def test_corrupt_state_falls_back_and_failed_publication_keeps_previous_file(self):
        rules = learn_from_corrections(None, self.pairs)["rules"]
        save_rules(rules)
        previous = self.rules_path.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("blocked")):
            with self.assertRaises(PermissionError):
                save_rules(LearningRules())
        self.assertEqual(self.rules_path.read_bytes(), previous)
        self.assertEqual(list(self.rules_path.parent.iterdir()), [self.rules_path])

        self.rules_path.write_text('{"version": 99}', encoding="utf-8")
        with self.assertLogs("mini_reader.corrections", level="WARNING"):
            self.assertEqual(load_rules(), LearningRules())

    def test_held_out_http_baseline_against_trained_reader(self):
        cases = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(len(cases), 8)
        test_ids = {case["invoice_id"] for case in cases}
        self.assertEqual(len(test_ids), len(cases))
        self.assertTrue(test_ids.isdisjoint(pair.invoice_id for pair in self.pairs))
        test_numbers = {case["expected"]["invoice_number"] for case in cases}
        self.assertEqual(len(test_numbers), len(cases))
        self.assertTrue(test_numbers.isdisjoint(pair.v2.receipt_number for pair in self.pairs))
        for case in cases:
            ExtractedInvoice.model_validate(case["baseline"])
            ExtractedInvoice.model_validate(case["expected"])

        source = str(PROJECT / "main.py")
        reader = create_app("process_purchase_document", source).test_client()
        learner = create_app("improve_extraction_from_corrections", source).test_client()
        self.assertEqual(reader.get("/health").get_json(), {"status": "ok"})
        self.assertEqual(learner.get("/health").get_json(), {"status": "ok"})
        self.assertEqual(learner.get("/").status_code, 405)
        self.assertEqual(learner.post("/health").status_code, 405)
        self.assertFalse(self.rules_path.exists())

        by_ocr = {case["request"]["documentText"]: case["baseline"] for case in cases}

        def fake_message(**kwargs):
            prompt = kwargs["messages"][0]["content"]
            ocr = prompt.split("OCR TEXT:\n", 1)[1]
            return SimpleNamespace(content=[SimpleNamespace(text=json.dumps(by_ocr[ocr]))])

        fake_client = SimpleNamespace(messages=SimpleNamespace(create=Mock(side_effect=fake_message)))

        def run_reader():
            with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "fixture-only"}):
                outputs = []
                for case in cases:
                    response = reader.post("/", json=case["request"])
                    self.assertEqual(response.status_code, 200)
                    outputs.append(response.get_json())
                return outputs

        scoped_pairs = [
            pair.model_copy(update={
                "organization_id": "test-org", "client_id": "test-client",
                "input_id": f"input-{pair.invoice_id}",
            })
            for pair in self.pairs
        ]
        with (
            patch("mini_reader.main.get_client", return_value=fake_client) as model_client,
            patch("mini_reader.main.load_all_snapshot_pairs", return_value=[*self.pairs, *scoped_pairs]),
        ):
            baseline = run_reader()
            response = learner.post("/")
            self.assertEqual(response.status_code, 200)
            batch = response.get_json()
            self.assertEqual(batch["rules_published"], {"provider_name": 1, "currency": 1})
            self.assertEqual(batch["knowledge"]["processedInputs"], 4)
            state = self.rules_path.read_bytes()
            self.assertEqual(learner.post("/").get_json(), batch)
            self.assertEqual(self.rules_path.read_bytes(), state)
            self.assertEqual(model_client.call_count, len(cases))
            trained = run_reader()
            self.assertEqual(model_client.call_count, len(cases) * 2)

        expected = [case["expected"] for case in cases]
        self.assertEqual(baseline, [case["baseline"] for case in cases])
        for case, base, improved in zip(cases, baseline, trained, strict=True):
            with self.subTest(invoice=case["invoice_id"], scenario=case["label"]):
                self.assertEqual(improved, case["expected"])
                untouched_fields = set(improved).difference(TARGET_FIELDS)
                self.assertEqual(
                    {field: improved[field] for field in untouched_fields},
                    {field: base[field] for field in untouched_fields},
                )

        def scores(outputs):
            matches = list(zip(outputs, expected, strict=True))
            invoices = sum(output == gold for output, gold in matches)
            fields = sum(output[field] == gold[field] for output, gold in matches for field in TARGET_FIELDS)
            return invoices, fields

        self.assertEqual(scores(baseline), (4, 12))
        self.assertEqual(scores(trained), (8, 16))
        print("Held-out: exact invoices 4/8 -> 8/8; target fields 12/16 -> 16/16; regressions 0/4")

    def test_reader_rejects_malformed_input_before_contacting_model(self):
        reader = create_app("process_purchase_document", str(PROJECT / "main.py")).test_client()
        errors = (
            ([1], "request body must be an object"),
            ({"documentText": 123}, "document text must be a string"),
            ({"documentText": "  "}, "empty document text"),
            ({"documentText": "OCR", "providerCuit": 123}, "provider CUIT must be a string"),
        )
        for payload, message in errors:
            with self.subTest(payload=payload), patch("mini_reader.main.get_client") as client:
                response = reader.post("/", json=payload)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json(), {"errorMsg": message})
                client.assert_not_called()
