import json
import os
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mini_reader.knowledge import AccountScope, index_approved_inputs, retrieve_rules
from mini_reader.learn import learn_from_corrections
from mini_reader.review import app
from mini_reader.snapshots import load_all_snapshot_pairs


def in_account(pair, organization, client):
    return pair.model_copy(update={
        "organization_id": organization,
        "client_id": client,
        "input_id": f"input-{pair.invoice_id}",
    })


class AccountKnowledgeTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "knowledge.sqlite3"
        self.pairs = load_all_snapshot_pairs()

    def test_unscoped_source_never_enters_index(self):
        self.assertEqual(
            index_approved_inputs(self.pairs, self.database),
            {"processedInputs": 0, "missingScope": 4, "invalidProvider": 0},
        )
        self.assertFalse(self.database.exists())

    def test_index_is_idempotent_per_input_and_retrieval_respects_both_ids(self):
        scope = AccountScope("org-a", "client-a")
        pairs = [in_account(pair, scope.organization_id, scope.client_id) for pair in self.pairs]
        index_approved_inputs(pairs, self.database)
        index_approved_inputs(pairs, self.database)
        with closing(sqlite3.connect(self.database)) as connection:
            records = connection.execute("SELECT input_id, evidence FROM correction_inputs").fetchall()
        self.assertEqual(len(records), 4)
        self.assertTrue(all(json.loads(evidence)["v2"]["total_amount"] is None for _, evidence in records))

        cuit = self.pairs[0].v2.provider.provider_cuit_read
        self.assertIn(cuit, retrieve_rules(scope, cuit, self.database).provider_names)
        for other in (None, AccountScope("org-b", "client-a"), AccountScope("org-a", "client-b")):
            self.assertFalse(retrieve_rules(other, cuit, self.database).provider_names)
        with self.assertRaises(ValueError):
            learn_from_corrections(None, [pairs[0], in_account(self.pairs[1], "org-b", "client-a")])

    def test_same_invoice_example_changes_only_with_own_account(self):
        with patch.dict(os.environ, {"FEX_DEMO_KNOWLEDGE_DB_PATH": str(self.database)}):
            client = app.test_client()
            first = client.get("/api/example/moneda?client=a").get_json()
            other = client.get("/api/example/moneda?client=b").get_json()
        self.assertEqual(first["baseline"], other["baseline"])
        self.assertEqual(first["changedFields"], ["currency"])
        self.assertEqual(first["corrected"]["currency"], "USD")
        self.assertEqual(other["corrected"]["currency"], "ARS")
        self.assertEqual(other["changedFields"], [])
