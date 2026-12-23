"""Core Bank Reconciliation Engine for multi-client QBO & Xero accounting firms.

Capabilities:
- R1: Exact 1-to-1 matching (amount, date window, normalized/aliased vendor, reference)
- R2: Single bank payment covering multiple open invoices/bills (bounded subset-sum)
- R3: Stripe & Shopify net-of-fee payout reconciliation with clearing account splits
- R4: Fuzzy vendor / wider date-window / FX-variance matching -> One-Click Approval Queue
- R5: Unmatched / ambiguous / variance routing -> Per-client Exceptions List (CSV/Sheets)
- Immutable SQLite Audit Trail with SHA-256 tamper-evident hash chaining
- Silent-failure prevention alerts (OAuth token expiry, broken connections, clearing residuals)
"""

from __future__ import annotations

import csv
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from difflib import SequenceMatcher
import hashlib
import io
from itertools import combinations
import json
from pathlib import Path
import re
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Tuple

from models import (
    BankTransaction,
    ClientConfig,
    Direction,
    JournalSplitLine,
    MatchResult,
    MatchStatus,
    OpenItem,
    RunAlert,
)


def quantize_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def normalize_name(raw: str, aliases: Dict[str, str]) -> str:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", raw.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    for alias_key, canonical in aliases.items():
        if alias_key.lower() in cleaned:
            return canonical.lower()
    # Strip common legal suffixes for better vendor matching
    cleaned = re.sub(r"\b(inc|llc|ltd|limited|gmbh|sp z o o|corp|co|plc)\b", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def name_similarity(a: str, b: str, aliases: Dict[str, str]) -> float:
    na = normalize_name(a, aliases)
    nb = normalize_name(b, aliases)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na in nb or nb in na:
        return 0.92
    tokens_a = set(na.split())
    tokens_b = set(nb.split())
    jaccard = len(tokens_a & tokens_b) / max(len(tokens_a | tokens_b), 1)
    seq = SequenceMatcher(None, na, nb).ratio()
    return round(max(seq, 0.55 * seq + 0.45 * jaccard), 4)


def reference_hits_doc(tx: BankTransaction, doc_number: str) -> bool:
    haystack = f"{tx.reference} {tx.memo} {tx.counterparty_raw}".upper()
    needle = doc_number.upper().strip()
    if not needle:
        return False
    return needle in haystack


class AuditTrailStore:
    """Append-only SQLite audit trail with SHA-256 hash chaining."""

    def __init__(self, db_path: str = ":memory:") -> None:
        self.conn = sqlite3.connect(db_path)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp_utc TEXT NOT NULL,
                run_id TEXT NOT NULL,
                client_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                tx_id TEXT NOT NULL,
                action TEXT NOT NULL,
                rule_id TEXT NOT NULL,
                confidence REAL NOT NULL,
                matched_docs TEXT NOT NULL,
                actor TEXT NOT NULL,
                notes TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                record_hash TEXT NOT NULL
            )
            """
        )
        self.conn.commit()

    def _last_hash(self) -> str:
        row = self.conn.execute(
            "SELECT record_hash FROM audit_events ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return row[0] if row else "GENESIS"

    def append(
        self,
        run_id: str,
        client: ClientConfig,
        match: MatchResult,
        actor: str = "engine:v1.0",
        notes: str = "",
    ) -> str:
        ts = datetime.now(timezone.utc).isoformat()
        prev_hash = self._last_hash()
        docs_json = json.dumps(match.matched_doc_numbers)
        payload = "|".join(
            [
                ts,
                run_id,
                client.client_id,
                client.platform.value,
                match.tx_id,
                match.status.value,
                match.rule_id,
                f"{match.confidence:.4f}",
                docs_json,
                actor,
                notes or match.reviewer_notes,
                prev_hash,
            ]
        )
        record_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
        self.conn.execute(
            """
            INSERT INTO audit_events (
                timestamp_utc, run_id, client_id, platform, tx_id, action,
                rule_id, confidence, matched_docs, actor, notes, prev_hash, record_hash
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ts,
                run_id,
                client.client_id,
                client.platform.value,
                match.tx_id,
                match.status.value,
                match.rule_id,
                match.confidence,
                docs_json,
                actor,
                notes or match.reviewer_notes,
                prev_hash,
                record_hash,
            ),
        )
        self.conn.commit()
        return record_hash

    def verify_chain(self) -> bool:
        rows = self.conn.execute(
            """
            SELECT timestamp_utc, run_id, client_id, platform, tx_id, action,
                   rule_id, confidence, matched_docs, actor, notes, prev_hash, record_hash
            FROM audit_events ORDER BY id ASC
            """
        ).fetchall()
        expected_prev = "GENESIS"
        for row in rows:
            (
                ts, run_id, cid, plat, tx_id, action, rule_id,
                conf, docs, actor, notes, prev_hash, rec_hash
            ) = row
            if prev_hash != expected_prev:
                return False
            payload = "|".join(
                [ts, run_id, cid, plat, tx_id, action, rule_id, f"{conf:.4f}", docs, actor, notes, prev_hash]
            )
            computed = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
            if computed != rec_hash:
                return False
            expected_prev = rec_hash
        return True

    def list_events(self, client_id: Optional[str] = None) -> List[Dict[str, Any]]:
        sql = "SELECT timestamp_utc, run_id, client_id, platform, tx_id, action, rule_id, confidence, matched_docs, actor, notes, record_hash FROM audit_events"
        params: Tuple[Any, ...] = ()
        if client_id:
            sql += " WHERE client_id = ?"
            params = (client_id,)
        sql += " ORDER BY id DESC"
        rows = self.conn.execute(sql, params).fetchall()
        return [
            {
                "timestamp_utc": r[0],
                "run_id": r[1],
                "client_id": r[2],
                "platform": r[3],
                "tx_id": r[4],
                "action": r[5],
                "rule_id": r[6],
                "confidence": r[7],
                "matched_docs": json.loads(r[8]),
                "actor": r[9],
                "notes": r[10],
                "record_hash": r[11],
            }
            for r in rows
        ]


class ReconciliationEngine:
    """Deterministic + configurable bank transaction matching engine."""

    def __init__(
        self,
        rules_config: Optional[Dict[str, Any]] = None,
        audit_store: Optional[AuditTrailStore] = None,
    ) -> None:
        if rules_config is None:
            cfg_path = Path(__file__).parent / "rules_config.json"
            rules_config = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.config = rules_config
        self.thresholds = rules_config["thresholds"]
        self.aliases = rules_config.get("vendor_aliases", {})
        self.alerts_cfg = rules_config.get("alerts", {})
        self.audit = audit_store or AuditTrailStore()

    def _status_for_confidence(self, client: ClientConfig, confidence: float) -> MatchStatus:
        if confidence >= self.thresholds["auto_post_min_confidence"] and client.auto_post_enabled:
            return MatchStatus.AUTO_POSTED
        if confidence >= self.thresholds["approval_queue_min_confidence"]:
            return MatchStatus.QUEUED_APPROVAL
        return MatchStatus.EXCEPTION

    def _eligible_open_items(
        self,
        tx: BankTransaction,
        open_items: Sequence[OpenItem],
        used_item_ids: set[str],
    ) -> List[OpenItem]:
        expected_types = {"INVOICE", "CLEARING_BATCH"} if tx.direction == Direction.INFLOW else {"BILL"}
        return [
            item
            for item in open_items
            if item.item_id not in used_item_ids
            and item.client_id == tx.client_id
            and item.item_type in expected_types
        ]

    def _try_payout_clearing_match(
        self,
        client: ClientConfig,
        tx: BankTransaction,
        candidates: Sequence[OpenItem],
    ) -> Optional[MatchResult]:
        """R3: Stripe & Shopify net-of-fee payout matching against clearing batches."""
        if tx.direction != Direction.INFLOW:
            return None

        tx_norm = normalize_name(f"{tx.counterparty_raw} {tx.memo} {tx.reference}", self.aliases)
        channel: Optional[str] = None
        if "stripe" in tx_norm:
            channel = "stripe"
        elif "shopify" in tx_norm:
            channel = "shopify"
        if not channel:
            return None

        batches = [c for c in candidates if c.item_type == "CLEARING_BATCH" and c.source_channel == channel]
        for batch in batches:
            day_gap = abs((tx.tx_date - batch.issue_date).days)
            if day_gap > self.thresholds["fuzzy_date_window_days"]:
                continue
            gross = quantize_money(batch.open_amount)
            expected_fee = quantize_money(batch.expected_fee or Decimal("0.00"))
            refunds = quantize_money(batch.expected_refunds)
            expected_net = quantize_money(gross - expected_fee - refunds)
            implied_fee = quantize_money(gross - refunds - tx.amount)

            if implied_fee < Decimal("0.00"):
                continue

            variance = quantize_money(abs(tx.amount - expected_net))
            fee_pct = float(implied_fee / gross) if gross > 0 else 1.0
            clearing_acct = client.clearing_accounts.get(channel, f"{channel.title()} Clearing")

            # Exact net match against Stripe/Shopify payout breakdown
            if variance <= Decimal(str(self.thresholds["amount_tolerance_abs"])):
                confidence = 0.98 if day_gap <= self.thresholds["exact_date_window_days"] else 0.91
                splits = [
                    JournalSplitLine(
                        account=f"{client.bank_account_code} {tx.bank_account}",
                        debit=tx.amount,
                        credit=Decimal("0.00"),
                        description=f"{channel.title()} net payout deposit ({batch.doc_number})",
                    ),
                    JournalSplitLine(
                        account=f"{client.fee_expense_account} Merchant Processing Fees",
                        debit=implied_fee,
                        credit=Decimal("0.00"),
                        description=f"{channel.title()} fee withheld ({fee_pct*100:.2f}%)",
                    ),
                ]
                if refunds > Decimal("0.00"):
                    splits.append(
                        JournalSplitLine(
                            account="4050 Sales Refunds & Allowances",
                            debit=refunds,
                            credit=Decimal("0.00"),
                            description=f"{channel.title()} payout refunds offset",
                        )
                    )
                splits.append(
                    JournalSplitLine(
                        account=f"{clearing_acct} {channel.title()} Clearing",
                        debit=Decimal("0.00"),
                        credit=gross,
                        description=f"Clear gross {channel.title()} settlement batch {batch.doc_number}",
                    )
                )
                return MatchResult(
                    tx_id=tx.tx_id,
                    client_id=client.client_id,
                    status=self._status_for_confidence(client, confidence),
                    rule_id="R3_PAYOUT_CLEARING",
                    rule_name=f"{channel.title()} Net-of-Fee Payout Clearing",
                    confidence=confidence,
                    matched_item_ids=[batch.item_id],
                    matched_doc_numbers=[batch.doc_number],
                    explanation=(
                        f"Matched {channel.title()} net deposit {tx.amount} against gross clearing batch "
                        f"{batch.doc_number} ({gross}) minus fee {implied_fee} ({fee_pct*100:.2f}%)"
                        + (f" & refunds {refunds}" if refunds > 0 else "")
                        + f"; clearing balance zeroes out."
                    ),
                    clearing_splits=splits,
                    variance_amount=variance,
                )

            # Implied fee is plausible, but differs from expected fee -> Queue or Exception
            if self.thresholds["payout_fee_min_pct"] <= fee_pct <= self.thresholds["payout_fee_max_pct"]:
                return MatchResult(
                    tx_id=tx.tx_id,
                    client_id=client.client_id,
                    status=MatchStatus.EXCEPTION,
                    rule_id="R3_PAYOUT_VARIANCE",
                    rule_name=f"{channel.title()} Payout Fee Variance",
                    confidence=0.62,
                    matched_item_ids=[batch.item_id],
                    matched_doc_numbers=[batch.doc_number],
                    exception_code="PAYOUT_FEE_VARIANCE",
                    explanation=(
                        f"Payout {tx.amount} differs from expected net {expected_net} by {variance} "
                        f"(likely FX adjustment, chargeback reserve, or unrecorded refund). Held from auto-post."
                    ),
                    variance_amount=variance,
                )
        return None

    def _try_exact_one_to_one(
        self,
        client: ClientConfig,
        tx: BankTransaction,
        candidates: Sequence[OpenItem],
    ) -> Optional[MatchResult]:
        """R1: Exact amount + date window + vendor/reference match."""
        tol = Decimal(str(self.thresholds["amount_tolerance_abs"]))
        exact_matches: List[Tuple[float, OpenItem, int, float, bool]] = []

        for item in candidates:
            if item.item_type == "CLEARING_BATCH":
                continue
            if abs(tx.amount - item.open_amount) > tol:
                continue
            day_gap = min(
                abs((tx.tx_date - item.issue_date).days),
                abs((tx.tx_date - item.due_date).days),
            )
            sim = name_similarity(tx.counterparty_raw, item.counterparty, self.aliases)
            ref_hit = reference_hits_doc(tx, item.doc_number)

            if ref_hit and day_gap <= 30:
                score = 0.99 if sim >= 0.6 else 0.96
                exact_matches.append((score, item, day_gap, sim, ref_hit))
            elif sim >= self.thresholds["vendor_fuzzy_min_similarity"] and day_gap <= self.thresholds["exact_date_window_days"]:
                score = round(0.95 + 0.04 * sim, 4)
                exact_matches.append((score, item, day_gap, sim, ref_hit))
            elif sim >= self.thresholds["vendor_fuzzy_min_similarity"] and day_gap <= self.thresholds["fuzzy_date_window_days"]:
                score = round(0.84 + 0.08 * sim, 4)
                exact_matches.append((score, item, day_gap, sim, ref_hit))

        if not exact_matches:
            return None

        # Ambiguity guard: two identical-amount open items with nearly identical scores
        exact_matches.sort(key=lambda x: x[0], reverse=True)
        if len(exact_matches) >= 2 and abs(exact_matches[0][0] - exact_matches[1][0]) < 0.03:
            doc_list = [m[1].doc_number for m in exact_matches[:2]]
            return MatchResult(
                tx_id=tx.tx_id,
                client_id=client.client_id,
                status=MatchStatus.EXCEPTION,
                rule_id="R5_AMBIGUOUS_MATCH",
                rule_name="Ambiguous Duplicate Candidate",
                confidence=0.68,
                matched_item_ids=[m[1].item_id for m in exact_matches[:2]],
                matched_doc_numbers=doc_list,
                exception_code="AMBIGUOUS_DUPLICATE",
                explanation=f"Multiple open items ({', '.join(doc_list)}) match exact amount {tx.amount} with equal score; requires human selection.",
            )

        best_score, item, day_gap, sim, ref_hit = exact_matches[0]
        is_exact_rule = best_score >= self.thresholds["auto_post_min_confidence"]
        rule_id = "R1_EXACT_1TO1" if is_exact_rule else "R4_FUZZY_DATE_VENDOR"
        rule_name = "Exact 1-to-1 Match" if is_exact_rule else "Fuzzy Vendor / Date-Window Match"
        return MatchResult(
            tx_id=tx.tx_id,
            client_id=client.client_id,
            status=self._status_for_confidence(client, best_score),
            rule_id=rule_id,
            rule_name=rule_name,
            confidence=best_score,
            matched_item_ids=[item.item_id],
            matched_doc_numbers=[item.doc_number],
            explanation=(
                f"Matched {tx.amount} to {item.doc_number} ({item.counterparty}) | "
                f"name_sim={sim:.0%}, date_gap={day_gap}d, ref_hit={ref_hit}."
            ),
        )

    def _try_multi_invoice_batch(
        self,
        client: ClientConfig,
        tx: BankTransaction,
        candidates: Sequence[OpenItem],
    ) -> Optional[MatchResult]:
        """R2: Single bank payment covering multiple open invoices/bills for the same counterparty."""
        tol = Decimal(str(self.thresholds["amount_tolerance_abs"]))
        max_k = int(self.thresholds["multi_invoice_max_items"])
        max_days = int(self.thresholds["multi_invoice_date_window_days"])

        # Group eligible items by counterparty that matches the transaction counterparty
        matched_vendor_items = [
            item
            for item in candidates
            if item.item_type in {"INVOICE", "BILL"}
            and name_similarity(tx.counterparty_raw, item.counterparty, self.aliases) >= self.thresholds["vendor_fuzzy_min_similarity"]
            and abs((tx.tx_date - item.issue_date).days) <= max_days
            and item.open_amount < tx.amount
        ]
        if len(matched_vendor_items) < 2:
            return None

        # Sort largest first to keep search fast & bounded
        pool = sorted(matched_vendor_items, key=lambda x: x.open_amount, reverse=True)[:15]
        solutions: List[Tuple[OpenItem, ...]] = []
        for k in range(2, min(max_k, len(pool)) + 1):
            for combo in combinations(pool, k):
                combo_sum = sum((c.open_amount for c in combo), Decimal("0.00"))
                if abs(combo_sum - tx.amount) <= tol:
                    solutions.append(combo)
            if solutions:
                break  # Prefer smallest clean bundle size

        if not solutions:
            return None

        if len(solutions) > 1:
            # Prefer a combination whose doc numbers appear in reference/memo
            scored = sorted(
                solutions,
                key=lambda comb: sum(1 for c in comb if reference_hits_doc(tx, c.doc_number)),
                reverse=True,
            )
            top_hits = sum(1 for c in scored[0] if reference_hits_doc(tx, c.doc_number))
            second_hits = sum(1 for c in scored[1] if reference_hits_doc(tx, c.doc_number))
            if top_hits == second_hits:
                return MatchResult(
                    tx_id=tx.tx_id,
                    client_id=client.client_id,
                    status=MatchStatus.EXCEPTION,
                    rule_id="R2_MULTI_AMBIGUOUS",
                    rule_name="Ambiguous Multi-Invoice Subset",
                    confidence=0.65,
                    exception_code="AMBIGUOUS_MULTI_SUBSET",
                    explanation=f"Found {len(solutions)} distinct invoice subsets summing to {tx.amount}; remittance advice needed.",
                )
            chosen = scored[0]
        else:
            chosen = solutions[0]

        ref_hits = sum(1 for c in chosen if reference_hits_doc(tx, c.doc_number))
        confidence = 0.97 if ref_hits >= 1 else 0.90
        docs = [c.doc_number for c in chosen]
        breakdown = " + ".join(f"{c.doc_number} ({c.open_amount})" for c in chosen)
        return MatchResult(
            tx_id=tx.tx_id,
            client_id=client.client_id,
            status=self._status_for_confidence(client, confidence),
            rule_id="R2_MULTI_INVOICE_BATCH",
            rule_name="Single Payment → Multiple Invoices",
            confidence=confidence,
            matched_item_ids=[c.item_id for c in chosen],
            matched_doc_numbers=docs,
            explanation=(
                f"Single bank payment {tx.amount} exactly covers {len(chosen)} open items: "
                f"{breakdown} (ref_hits={ref_hits}/{len(chosen)})."
            ),
        )

    def _try_fx_or_small_variance(
        self,
        client: ClientConfig,
        tx: BankTransaction,
        candidates: Sequence[OpenItem],
    ) -> Optional[MatchResult]:
        """R4b: Vendor + reference/date match with small FX or bank wire fee variance."""
        max_pct = float(self.thresholds["fx_variance_tolerance_pct"])
        for item in candidates:
            if item.item_type == "CLEARING_BATCH":
                continue
            sim = name_similarity(tx.counterparty_raw, item.counterparty, self.aliases)
            ref_hit = reference_hits_doc(tx, item.doc_number)
            if not (ref_hit or sim >= self.thresholds["vendor_fuzzy_min_similarity"]):
                continue
            variance = quantize_money(abs(tx.amount - item.open_amount))
            pct_diff = float(variance / item.open_amount) if item.open_amount > 0 else 1.0
            day_gap = min(
                abs((tx.tx_date - item.issue_date).days),
                abs((tx.tx_date - item.due_date).days),
            )
            if 0 < pct_diff <= max_pct and day_gap <= self.thresholds["fuzzy_date_window_days"]:
                conf = 0.86 if ref_hit else 0.79
                return MatchResult(
                    tx_id=tx.tx_id,
                    client_id=client.client_id,
                    status=MatchStatus.QUEUED_APPROVAL,
                    rule_id="R4_FX_OR_WIRE_VARIANCE",
                    rule_name="Small FX / Bank Fee Variance",
                    confidence=conf,
                    matched_item_ids=[item.item_id],
                    matched_doc_numbers=[item.doc_number],
                    explanation=(
                        f"Matched {item.doc_number} ({item.open_amount}) with {variance} ({pct_diff*100:.2f}%) "
                        f"variance — likely intermediary wire fee or FX spread. Queued for 1-click approval."
                    ),
                    variance_amount=variance,
                )
        return None

    def run_client_reconciliation(
        self,
        client: ClientConfig,
        bank_txs: Sequence[BankTransaction],
        open_items: Sequence[OpenItem],
        run_id: str = "RUN-2026-12-23",
    ) -> Tuple[List[MatchResult], List[RunAlert]]:
        alerts: List[RunAlert] = []
        now_iso = datetime.now(timezone.utc).isoformat()

        if not client.connection_healthy:
            alerts.append(
                RunAlert(
                    alert_id=f"ALT-{client.client_id}-CONN",
                    severity="CRITICAL",
                    client_id=client.client_id,
                    client_name=client.name,
                    platform=client.platform.value,
                    code="OAUTH_TOKEN_REVOKED",
                    message=f"{client.platform.value} API connection failed for {client.name}: refresh token expired/revoked.",
                    recommended_action=f"Reconnect {client.platform.value} OAuth2 for {client.name} in Settings -> Client Connections.",
                    timestamp_utc=now_iso,
                )
            )
            return [], alerts

        expiry_warn = int(self.alerts_cfg.get("alert_on_oauth_expiry_days", 7))
        if client.token_expires_in_days <= expiry_warn:
            alerts.append(
                RunAlert(
                    alert_id=f"ALT-{client.client_id}-EXP",
                    severity="WARNING",
                    client_id=client.client_id,
                    client_name=client.name,
                    platform=client.platform.value,
                    code="OAUTH_EXPIRING_SOON",
                    message=f"{client.platform.value} refresh token for {client.name} expires in {client.token_expires_in_days} days.",
                    recommended_action="Trigger background token rotation or re-authorize before month-end close.",
                    timestamp_utc=now_iso,
                )
            )

        results: List[MatchResult] = []
        used_item_ids: set[str] = set()

        for tx in bank_txs:
            eligible = self._eligible_open_items(tx, open_items, used_item_ids)
            match = (
                self._try_payout_clearing_match(client, tx, eligible)
                or self._try_exact_one_to_one(client, tx, eligible)
                or self._try_multi_invoice_batch(client, tx, eligible)
                or self._try_fx_or_small_variance(client, tx, eligible)
            )
            if match is None:
                match = MatchResult(
                    tx_id=tx.tx_id,
                    client_id=client.client_id,
                    status=MatchStatus.EXCEPTION,
                    rule_id="R5_UNMATCHED",
                    rule_name="No Open Item Found",
                    confidence=0.0,
                    exception_code="NO_OPEN_ITEM",
                    explanation=(
                        f"No open {'invoice/clearing batch' if tx.direction == Direction.INFLOW else 'bill'} "
                        f"matches {tx.counterparty_raw} ({tx.amount} on {tx.tx_date.isoformat()}). "
                        f"Verify missing bill/invoice, unrecorded subscription, or owner draw."
                    ),
                )

            if match.status in (MatchStatus.AUTO_POSTED, MatchStatus.QUEUED_APPROVAL):
                used_item_ids.update(match.matched_item_ids)

            results.append(match)
            self.audit.append(run_id=run_id, client=client, match=match, actor="engine:v1.0")

        return results, alerts

    def approve_match(
        self,
        client: ClientConfig,
        match: MatchResult,
        reviewer: str,
        notes: str = "",
        run_id: str = "RUN-2026-12-23",
    ) -> MatchResult:
        match.status = MatchStatus.APPROVED
        match.approved_by = reviewer
        if notes:
            match.reviewer_notes = notes
        self.audit.append(run_id=run_id, client=client, match=match, actor=reviewer, notes=notes)
        return match

    @staticmethod
    def export_exceptions_csv(
        client: ClientConfig,
        bank_txs: Sequence[BankTransaction],
        results: Sequence[MatchResult],
    ) -> str:
        tx_map = {t.tx_id: t for t in bank_txs}
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Client",
                "Platform",
                "Bank Tx ID",
                "Date",
                "Direction",
                "Counterparty",
                "Amount",
                "Currency",
                "Reference",
                "Exception Code",
                "Why It Didn't Match",
                "Candidate Docs",
                "Variance",
                "Reviewer Notes",
            ]
        )
        for res in results:
            if res.status != MatchStatus.EXCEPTION:
                continue
            tx = tx_map[res.tx_id]
            writer.writerow(
                [
                    client.name,
                    client.platform.value,
                    tx.tx_id,
                    tx.tx_date.isoformat(),
                    tx.direction.value,
                    tx.counterparty_raw,
                    str(tx.amount),
                    tx.currency,
                    tx.reference,
                    res.exception_code or "REVIEW",
                    res.explanation,
                    ", ".join(res.matched_doc_numbers),
                    str(res.variance_amount),
                    res.reviewer_notes,
                ]
            )
        return buf.getvalue()
