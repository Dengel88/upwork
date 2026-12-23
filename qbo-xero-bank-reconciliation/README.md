# Multi-Client QBO & Xero Bank Reconciliation Engine (5-Client Pilot MVP)

**Live Interactive Pilot Dashboard:** [https://dengel88.github.io/upwork/qbo-xero-bank-reconciliation/](https://dengel88.github.io/upwork/qbo-xero-bank-reconciliation/)

Built by **Ayman K. | Synndicate AI** for accounting firms reconciling multi-entity client books across **QuickBooks Online (API v3)** and **Xero (API v2.0)**.

---

## What Is Included in This Prototype

1. **Interactive 5-Client Pilot Dashboard (`./index.html`)**
   - Preloaded with 3 QuickBooks Online clients + 2 Xero clients (`USD`, `EUR`, `GBP`).
   - **Month-End Close Tracker:** % reconciled, open items, 1-click queue, exceptions, clearing account residuals, OAuth token TTL, last run.
   - **Matching Workbench & 1-Click Approval Queue:** inspect balanced Stripe/Shopify clearing splits, inspect official QBO v3 / Xero v2 JSON posting payloads, approve in 1 click or reject to Exceptions.
   - **Per-Client Exceptions List (Google Sheets Mirror):** plain-English mismatch reasons, editable reviewer notes, instant CSV export.
   - **Immutable Audit Trail:** every auto-match, rule fired, human approval, and manual resolution recorded with SHA-256 hash chaining.
   - **Live Rules Configurator + Staff Playbook:** adjust confidence thresholds, date windows, FX variance caps, and vendor aliases — re-run matching live in the browser.
   - **No-Code Client Onboarding (`+ Add Client`)** & **Loud Failure Alerting (`Test Failure Alert`)**.

2. **Working Python Reconciliation Engine (`./engine/`)**
   - `models.py` — typed domain models (`ClientConfig`, `BankTransaction`, `OpenItem`, `MatchResult`, `JournalSplitLine`, `RunAlert`).
   - `reconciliation_engine.py` — deterministic matching rules (`R1` exact 1-to-1, `R2` 1-to-N multi-invoice bounded subset-sum, `R3` Stripe/Shopify net-of-fee clearing splits, `R4` fuzzy/FX variance queue, `R5` ambiguity & exception guardrails), append-only SQLite SHA-256 audit store, and CSV exceptions exporter.
   - `connectors.py` — official Intuit QBO Accounting API v3 (`minorversion=75`, `realmId`) and Xero Accounting API v2.0 (`Xero-tenant-id`) connectors with OAuth2 error handling and HTTP 429 exponential backoff.
   - `rules_config.json` — human-editable rules file.
   - `test_reconciliation_engine.py` — 8 automated unit tests covering all pilot scenarios.

3. **Staff Documentation (`./RULES_PLAYBOOK.md`)**
   - Plain-English guide so accounting staff can adjust thresholds, add vendor aliases, and onboard new clients without touching code.

---

## Run the Python Engine Tests Locally

Zero external pip dependencies required (Python 3.10+ standard library):

```bash
python -m unittest discover -s engine -v
```

---

## Accounting Integrity Note (Official APIs Only)

Neither the QuickBooks Online API nor the Xero API provides an unsupported "tick bank statement line as reconciled" endpoint. Production-safe automation works by posting properly referenced official `Payment` / `BillPayment` / `JournalEntry` (QBO) or `Payments` / `ManualJournals` (Xero) records against **Undeposited Funds** or dedicated **Stripe/Shopify Clearing Accounts**. This causes QBO and Xero native bank feeds to auto-match cleanly 1-to-1 while ensuring clearing accounts zero out at month-end.
