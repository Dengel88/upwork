"""Automated test suite for the QBO & Xero Bank Reconciliation Engine."""

from __future__ import annotations

from decimal import Decimal
import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).parent))

from connectors import QuickBooksOnlineConnector, XeroConnector, make_connector
from models import MatchStatus, Platform
from reconciliation_engine import ReconciliationEngine
from sample_pilot_data import build_pilot_dataset


class TestReconciliationEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = ReconciliationEngine()
        self.clients, self.txs, self.items = build_pilot_dataset()
        self.client_map = {c.client_id: c for c in self.clients}

    def test_pilot_has_three_qbo_and_two_xero_clients(self) -> None:
        qbo_count = sum(1 for c in self.clients if c.platform == Platform.QBO)
        xero_count = sum(1 for c in self.clients if c.platform == Platform.XERO)
        self.assertEqual(qbo_count, 3)
        self.assertEqual(xero_count, 2)

    def test_stripe_and_shopify_net_of_fee_clearing_balances_to_zero(self) -> None:
        client = self.client_map["cli_northstar"]
        results, alerts = self.engine.run_client_reconciliation(
            client, self.txs[client.client_id], self.items[client.client_id]
        )
        self.assertEqual(len(alerts), 0)
        by_tx = {r.tx_id: r for r in results}

        # Stripe net deposit: $4,847.20 + $152.80 fee = $5,000.00 clearing credit
        stripe_res = by_tx["BTX-NS-101"]
        self.assertEqual(stripe_res.status, MatchStatus.AUTO_POSTED)
        self.assertEqual(stripe_res.rule_id, "R3_PAYOUT_CLEARING")
        total_dr = sum(s.debit for s in stripe_res.clearing_splits)
        total_cr = sum(s.credit for s in stripe_res.clearing_splits)
        self.assertEqual(total_dr, Decimal("5000.00"))
        self.assertEqual(total_cr, Decimal("5000.00"))

        # Shopify net deposit with refunds: $8,214.50 + $245.50 fee + $160.00 refund = $8,620.00
        shopify_res = by_tx["BTX-NS-102"]
        self.assertEqual(shopify_res.status, MatchStatus.AUTO_POSTED)
        self.assertEqual(sum(s.debit for s in shopify_res.clearing_splits), Decimal("8620.00"))
        self.assertEqual(sum(s.credit for s in shopify_res.clearing_splits), Decimal("8620.00"))

        # Unlabeled card charge -> exception
        exc_res = by_tx["BTX-NS-104"]
        self.assertEqual(exc_res.status, MatchStatus.EXCEPTION)
        self.assertEqual(exc_res.exception_code, "NO_OPEN_ITEM")

    def test_single_payment_covering_multiple_invoices_and_wire_fee_variance(self) -> None:
        client = self.client_map["cli_vistula"]
        results, _ = self.engine.run_client_reconciliation(
            client, self.txs[client.client_id], self.items[client.client_id]
        )
        by_tx = {r.tx_id: r for r in results}

        batch = by_tx["BTX-VL-201"]
        self.assertEqual(batch.status, MatchStatus.AUTO_POSTED)
        self.assertEqual(batch.rule_id, "R2_MULTI_INVOICE_BATCH")
        self.assertEqual(set(batch.matched_doc_numbers), {"INV-2041", "INV-2048", "INV-2055"})

        wire_var = by_tx["BTX-VL-203"]
        self.assertEqual(wire_var.status, MatchStatus.QUEUED_APPROVAL)
        self.assertEqual(wire_var.rule_id, "R4_FX_OR_WIRE_VARIANCE")
        self.assertEqual(wire_var.variance_amount, Decimal("25.00"))

    def test_ambiguous_duplicate_and_oauth_expiry_alert(self) -> None:
        client = self.client_map["cli_peak"]
        results, alerts = self.engine.run_client_reconciliation(
            client, self.txs[client.client_id], self.items[client.client_id]
        )
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].code, "OAUTH_EXPIRING_SOON")

        by_tx = {r.tx_id: r for r in results}
        self.assertEqual(by_tx["BTX-PH-301"].status, MatchStatus.QUEUED_APPROVAL)
        self.assertEqual(by_tx["BTX-PH-302"].status, MatchStatus.EXCEPTION)
        self.assertEqual(by_tx["BTX-PH-302"].exception_code, "AMBIGUOUS_DUPLICATE")

    def test_xero_multi_invoice_and_payout_fee_variance_exception(self) -> None:
        client = self.client_map["cli_harbour"]
        results, _ = self.engine.run_client_reconciliation(
            client, self.txs[client.client_id], self.items[client.client_id]
        )
        by_tx = {r.tx_id: r for r in results}

        self.assertEqual(by_tx["BTX-HR-401"].status, MatchStatus.AUTO_POSTED)
        self.assertEqual(by_tx["BTX-HR-402"].status, MatchStatus.QUEUED_APPROVAL)
        self.assertEqual(set(by_tx["BTX-HR-402"].matched_doc_numbers), {"INV-311", "INV-319"})
        self.assertEqual(by_tx["BTX-HR-403"].status, MatchStatus.EXCEPTION)
        self.assertEqual(by_tx["BTX-HR-403"].exception_code, "PAYOUT_FEE_VARIANCE")

    def test_broken_connection_triggers_critical_alert_and_fails_loudly(self) -> None:
        client = self.client_map["cli_baltic"]
        client.connection_healthy = False
        results, alerts = self.engine.run_client_reconciliation(
            client, self.txs[client.client_id], self.items[client.client_id]
        )
        self.assertEqual(results, [])
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].severity, "CRITICAL")
        self.assertEqual(alerts[0].code, "OAUTH_TOKEN_REVOKED")

    def test_audit_trail_chain_approval_and_csv_export(self) -> None:
        client = self.client_map["cli_harbour"]
        results, _ = self.engine.run_client_reconciliation(
            client, self.txs[client.client_id], self.items[client.client_id]
        )
        queued = [r for r in results if r.status == MatchStatus.QUEUED_APPROVAL][0]
        self.engine.approve_match(client, queued, reviewer="Anna Kowalska", notes="Verified remittance PDF")

        self.assertEqual(queued.status, MatchStatus.APPROVED)
        self.assertEqual(queued.approved_by, "Anna Kowalska")
        self.assertTrue(self.engine.audit.verify_chain())

        events = self.engine.audit.list_events(client_id=client.client_id)
        self.assertGreaterEqual(len(events), 4)
        self.assertEqual(events[0]["actor"], "Anna Kowalska")
        self.assertEqual(events[0]["action"], "APPROVED")

        csv_out = self.engine.export_exceptions_csv(client, self.txs[client.client_id], results)
        self.assertIn("PAYOUT_FEE_VARIANCE", csv_out)
        self.assertIn("BTX-HR-403", csv_out)

    def test_official_api_payload_builders(self) -> None:
        qbo_client = self.client_map["cli_northstar"]
        qbo_conn = make_connector(qbo_client)
        self.assertIsInstance(qbo_conn, QuickBooksOnlineConnector)
        qbo_results, _ = self.engine.run_client_reconciliation(
            qbo_client, self.txs[qbo_client.client_id], self.items[qbo_client.client_id]
        )
        qbo_payload = qbo_conn.build_posting_payload(qbo_results[0], Decimal("4847.20"), "2026-12-18")
        self.assertIn("/journalentry?minorversion=75", qbo_payload["endpoint"])

        xero_client = self.client_map["cli_baltic"]
        xero_conn = make_connector(xero_client)
        self.assertIsInstance(xero_conn, XeroConnector)
        xero_results, _ = self.engine.run_client_reconciliation(
            xero_client, self.txs[xero_client.client_id], self.items[xero_client.client_id]
        )
        xero_payload = xero_conn.build_posting_payload(xero_results[0], Decimal("9675.40"), "2026-12-19")
        self.assertEqual(xero_payload["endpoint"], "/api.xro/2.0/ManualJournals")
        self.assertEqual(xero_payload["headers"]["Xero-tenant-id"], xero_client.external_tenant_id)


if __name__ == "__main__":
    unittest.main(verbosity=2)
