"""Domain models for multi-client QBO & Xero bank reconciliation."""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Any, Dict, List, Optional


class Platform(str, Enum):
    QBO = "QBO"
    XERO = "XERO"


class MatchStatus(str, Enum):
    AUTO_POSTED = "AUTO_POSTED"
    QUEUED_APPROVAL = "QUEUED_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    EXCEPTION = "EXCEPTION"


class Direction(str, Enum):
    INFLOW = "INFLOW"    # Customer payment / payout deposit
    OUTFLOW = "OUTFLOW"  # Vendor bill payment / spend money


@dataclass
class ClientConfig:
    client_id: str
    name: str
    platform: Platform
    currency: str
    external_tenant_id: str  # QBO realmId or Xero-tenant-id
    bank_account_code: str
    clearing_accounts: Dict[str, str] = field(default_factory=dict)  # {"stripe": "1080", "shopify": "1085"}
    fee_expense_account: str = "6120"
    auto_post_enabled: bool = True
    token_expires_in_days: int = 45
    connection_healthy: bool = True


@dataclass
class BankTransaction:
    tx_id: str
    client_id: str
    tx_date: date
    amount: Decimal  # Always positive; direction controls sign
    direction: Direction
    counterparty_raw: str
    reference: str = ""
    memo: str = ""
    currency: str = "USD"
    bank_account: str = "Operating"


@dataclass
class OpenItem:
    item_id: str
    client_id: str
    doc_number: str
    item_type: str  # "INVOICE" | "BILL" | "CLEARING_BATCH"
    counterparty: str
    issue_date: date
    due_date: date
    open_amount: Decimal
    currency: str = "USD"
    source_channel: Optional[str] = None  # "stripe" | "shopify" | None
    expected_fee: Optional[Decimal] = None
    expected_refunds: Decimal = Decimal("0.00")


@dataclass
class JournalSplitLine:
    account: str
    debit: Decimal
    credit: Decimal
    description: str


@dataclass
class MatchResult:
    tx_id: str
    client_id: str
    status: MatchStatus
    rule_id: str
    rule_name: str
    confidence: float
    matched_item_ids: List[str] = field(default_factory=list)
    matched_doc_numbers: List[str] = field(default_factory=list)
    explanation: str = ""
    exception_code: Optional[str] = None
    reviewer_notes: str = ""
    approved_by: Optional[str] = None
    clearing_splits: List[JournalSplitLine] = field(default_factory=list)
    variance_amount: Decimal = Decimal("0.00")

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["status"] = self.status.value
        d["variance_amount"] = str(self.variance_amount)
        d["clearing_splits"] = [
            {
                "account": s.account,
                "debit": str(s.debit),
                "credit": str(s.credit),
                "description": s.description,
            }
            for s in self.clearing_splits
        ]
        return d


@dataclass
class RunAlert:
    alert_id: str
    severity: str  # "CRITICAL" | "WARNING"
    client_id: str
    client_name: str
    platform: str
    code: str
    message: str
    recommended_action: str
    timestamp_utc: str
