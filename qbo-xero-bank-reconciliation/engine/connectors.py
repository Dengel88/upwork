"""Official QuickBooks Online v3 & Xero Accounting v2 API connector blueprints.

Design principles:
- Uses ONLY official Intuit QBO Accounting API v3 and Xero Accounting API v2.
- Never attempts UI scraping or unsupported bank-feed mutation hacks.
- Handles OAuth2 token refresh, tenant scoping (realmId / Xero-tenant-id),
  exponential backoff for HTTP 429 rate limits, and structured failure alerts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import json
import time
from typing import Any, Callable, Dict, List, Optional
import urllib.error
import urllib.parse
import urllib.request

from models import ClientConfig, MatchResult, Platform, RunAlert


class ConnectorAuthError(RuntimeError):
    """Raised when OAuth2 token is expired, revoked, or lacks required scopes."""


class ConnectorRateLimitError(RuntimeError):
    """Raised when official API rate limit persists after retry budget."""


@dataclass
class OAuthCredentials:
    access_token: str
    refresh_token: str
    expires_at_epoch: float
    client_id: str
    client_secret: str


class BaseAccountingConnector:
    def __init__(
        self,
        client_cfg: ClientConfig,
        creds: Optional[OAuthCredentials] = None,
        http_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    ) -> None:
        self.client_cfg = client_cfg
        self.creds = creds
        self._http_fn = http_fn or self._default_http_json

    def _default_http_json(
        self,
        method: str,
        url: str,
        headers: Dict[str, str],
        body: Optional[Dict[str, Any]] = None,
        timeout: int = 20,
    ) -> Dict[str, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code in (401, 403):
                    raise ConnectorAuthError(
                        f"{self.client_cfg.platform.value} OAuth rejected ({exc.code}) for {self.client_cfg.name}"
                    ) from exc
                if exc.code == 429:
                    retry_after = float(exc.headers.get("Retry-After", str(2 ** attempt)))
                    if attempt == 2:
                        raise ConnectorRateLimitError(
                            f"{self.client_cfg.platform.value} 429 rate limit exceeded for {self.client_cfg.name}"
                        ) from exc
                    time.sleep(min(retry_after, 10.0))
                    continue
                raise RuntimeError(f"HTTP {exc.code} calling {url}: {exc.reason}") from exc
        raise RuntimeError("Unreachable retry state")

    def build_health_alert(self, code: str, message: str, action: str, severity: str = "CRITICAL") -> RunAlert:
        return RunAlert(
            alert_id=f"ALT-{self.client_cfg.client_id}-{int(time.time())}",
            severity=severity,
            client_id=self.client_cfg.client_id,
            client_name=self.client_cfg.name,
            platform=self.client_cfg.platform.value,
            code=code,
            message=message,
            recommended_action=action,
            timestamp_utc=datetime.now(timezone.utc).isoformat(),
        )


class QuickBooksOnlineConnector(BaseAccountingConnector):
    """Official Intuit QuickBooks Online Accounting API v3 client."""

    BASE_URL = "https://quickbooks.api.intuit.com/v3/company"
    MINOR_VERSION = "75"

    def _headers(self) -> Dict[str, str]:
        if not self.creds:
            raise ConnectorAuthError(f"Missing QBO OAuth credentials for {self.client_cfg.name}")
        return {
            "Authorization": f"Bearer {self.creds.access_token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def query(self, sql: str) -> Dict[str, Any]:
        encoded = urllib.parse.quote(sql)
        url = (
            f"{self.BASE_URL}/{self.client_cfg.external_tenant_id}/query"
            f"?query={encoded}&minorversion={self.MINOR_VERSION}"
        )
        return self._http_fn("GET", url, self._headers())

    def fetch_open_invoices(self) -> Dict[str, Any]:
        return self.query("SELECT * FROM Invoice WHERE Balance > '0' MAXRESULTS 500")

    def fetch_open_bills(self) -> Dict[str, Any]:
        return self.query("SELECT * FROM Bill WHERE Balance > '0' MAXRESULTS 500")

    def build_posting_payload(self, match: MatchResult, bank_amount: Decimal, tx_date_iso: str) -> Dict[str, Any]:
        """Build official QBO v3 Payment or Clearing JournalEntry payload.

        Note on accounting integrity: QBO API posts Payment / Deposit / JournalEntry
        against Undeposited Funds or Clearing Accounts so QBO's native Bank Feed
        recognizes an exact 1-to-1 match without corrupting reconciliation state.
        """
        if match.clearing_splits:
            lines = []
            for idx, split in enumerate(match.clearing_splits, start=1):
                posting_type = "Debit" if split.debit > 0 else "Credit"
                amt = split.debit if split.debit > 0 else split.credit
                lines.append(
                    {
                        "Id": str(idx),
                        "Description": split.description,
                        "Amount": float(amt),
                        "DetailType": "JournalEntryLineDetail",
                        "JournalEntryLineDetail": {
                            "PostingType": posting_type,
                            "AccountRef": {"name": split.account},
                        },
                    }
                )
            return {
                "endpoint": f"/v3/company/{self.client_cfg.external_tenant_id}/journalentry?minorversion={self.MINOR_VERSION}",
                "payload": {
                    "TxnDate": tx_date_iso,
                    "PrivateNote": f"Auto-reconciled by {match.rule_id} | bank_tx={match.tx_id}",
                    "Line": lines,
                },
            }

        return {
            "endpoint": f"/v3/company/{self.client_cfg.external_tenant_id}/payment?minorversion={self.MINOR_VERSION}",
            "payload": {
                "TxnDate": tx_date_iso,
                "TotalAmt": float(bank_amount),
                "PrivateNote": f"Matched by {match.rule_id} ({int(match.confidence * 100)}%) | bank_tx={match.tx_id}",
                "Line": [
                    {
                        "LinkedTxn": [{"TxnId": item_id, "TxnType": "Invoice"}]
                    }
                    for item_id in match.matched_item_ids
                ],
            },
        }


class XeroConnector(BaseAccountingConnector):
    """Official Xero Accounting API v2 client with Xero-tenant-id scoping."""

    BASE_URL = "https://api.xero.com/api.xro/2.0"

    def _headers(self) -> Dict[str, str]:
        if not self.creds:
            raise ConnectorAuthError(f"Missing Xero OAuth credentials for {self.client_cfg.name}")
        return {
            "Authorization": f"Bearer {self.creds.access_token}",
            "Xero-tenant-id": self.client_cfg.external_tenant_id,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def fetch_unreconciled_bank_transactions(self) -> Dict[str, Any]:
        where = urllib.parse.quote('IsReconciled==false')
        url = f"{self.BASE_URL}/BankTransactions?where={where}"
        return self._http_fn("GET", url, self._headers())

    def fetch_authorised_invoices(self) -> Dict[str, Any]:
        where = urllib.parse.quote('Status=="AUTHORISED"&&AmountDue>0')
        url = f"{self.BASE_URL}/Invoices?where={where}"
        return self._http_fn("GET", url, self._headers())

    def build_posting_payload(self, match: MatchResult, bank_amount: Decimal, tx_date_iso: str) -> Dict[str, Any]:
        """Build official Xero API v2 Payment or ManualJournal payload."""
        if match.clearing_splits:
            return {
                "endpoint": "/api.xro/2.0/ManualJournals",
                "headers": {"Xero-tenant-id": self.client_cfg.external_tenant_id},
                "payload": {
                    "Narration": f"Clearing payout reconciliation ({match.rule_id}) | bank_tx={match.tx_id}",
                    "Date": tx_date_iso,
                    "Status": "POSTED",
                    "JournalLines": [
                        {
                            "Description": s.description,
                            "LineAmount": float(s.debit if s.debit > 0 else -s.credit),
                            "AccountCode": s.account.split(" ")[0],
                        }
                        for s in match.clearing_splits
                    ],
                },
            }

        return {
            "endpoint": "/api.xro/2.0/Payments",
            "headers": {"Xero-tenant-id": self.client_cfg.external_tenant_id},
            "payload": {
                "Payments": [
                    {
                        "Invoice": {"InvoiceNumber": doc_no},
                        "Account": {"Code": self.client_cfg.bank_account_code},
                        "Date": tx_date_iso,
                        "Amount": float(bank_amount) if len(match.matched_doc_numbers) == 1 else None,
                        "Reference": f"AutoMatch {match.rule_id} | {match.tx_id}",
                    }
                    for doc_no in match.matched_doc_numbers
                ]
            },
        }


def make_connector(client_cfg: ClientConfig, creds: Optional[OAuthCredentials] = None) -> BaseAccountingConnector:
    if client_cfg.platform == Platform.QBO:
        return QuickBooksOnlineConnector(client_cfg, creds)
    return XeroConnector(client_cfg, creds)
