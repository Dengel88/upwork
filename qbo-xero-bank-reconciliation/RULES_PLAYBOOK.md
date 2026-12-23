# Staff Rules Playbook — Updating Reconciliation Rules Without a Developer

This guide is written for accounting and month-end close staff. All matching rules live in `engine/rules_config.json` (and can also be tuned directly in the **Rules & Staff Playbook** tab of the dashboard).

---

## 1. How Every Bank Transaction Is Routed

Every imported bank feed line passes through 5 deterministic rules in order:

1. **R3 — Stripe & Shopify Net-of-Fee Clearing**
   - Matches net bank deposits against gross clearing batches (`Stripe Clearing` / `Shopify Clearing`) after deducting merchant processing fees and refunds.
   - Auto-generates a balanced split entry (`Dr Bank` + `Dr Processing Fees` + `Dr Refunds` = `Cr Clearing`) so clearing accounts close at **$0.00**.
   - If the implied fee differs from the expected payout breakdown (e.g., chargeback, FX spread, or reserve hold), it **never auto-posts** — it routes to Exceptions with `PAYOUT_FEE_VARIANCE`.
2. **R1 — Exact 1-to-1 Match**
   - Exact amount (`±$0.01`), date within `exact_date_window_days`, and matching vendor/customer name (or invoice number in bank reference).
   - If two identical-amount open items tie on score, the engine refuses to guess and flags `AMBIGUOUS_DUPLICATE`.
3. **R2 — Single Payment → Multiple Invoices**
   - Matches one lump-sum bank receipt against 2 to `multi_invoice_max_items` open invoices for the same customer.
   - If invoice numbers appear in the bank memo/reference, confidence is high (eligible for Auto-Post); otherwise it enters the **1-Click Approval Queue**.
4. **R4 — Fuzzy Date / Small Wire or FX Variance**
   - Catches payments that settle slightly outside the exact date window or arrive net of a small intermediary SWIFT/SEPA fee (within `fx_variance_tolerance_pct`).
   - Always routed to **1-Click Approval Queue** for human sign-off.
5. **R5 — Exceptions List**
   - Everything else lands in the client's Exceptions tab (and Google Sheets mirror) with an explicit `exception_code`, plain-English explanation, and an editable `Reviewer Notes` column.

---

## 2. Thresholds You Can Safely Change

Open `engine/rules_config.json` (or use the UI sliders and click **Export rules_config.json**):

| Setting | Default | What It Controls |
| :--- | :--- | :--- |
| `auto_post_min_confidence` | `0.95` (95%) | Minimum score required to post automatically. Raise to `0.99` during week 1 if you want stricter manual sign-off. |
| `approval_queue_min_confidence` | `0.75` (75%) | Minimum score for 1-Click Queue. Anything lower goes to Exceptions. |
| `exact_date_window_days` | `3` | Days allowed between invoice/bill date and bank settlement for full R1 score. |
| `fuzzy_date_window_days` | `7` | Extended window allowed for 1-Click Queue matches. |
| `fx_variance_tolerance_pct` | `0.015` (1.5%) | Maximum wire fee or FX spread allowed into 1-Click Queue. |
| `multi_invoice_max_items` | `5` | Max number of invoices combined against one bank payment. |

---

## 3. Adding a New Vendor Bank-Feed Alias

When a bank statement displays a messy merchant descriptor (e.g., `AMZN MKTP EU*492`), add one line under `vendor_aliases` in `engine/rules_config.json`:

```json
"vendor_aliases": {
  "amzn mktp": "Amazon Business",
  "goog *ads": "Google Ads"
}
```

Save the file — the next scheduled run picks up the new alias immediately with zero code changes.

---

## 4. Onboarding a New Client File (Client #6+)

1. Open the dashboard and click **+ Add Client**.
2. Choose **QuickBooks Online (OAuth2)** or **Xero (OAuth2 + PKCE)** and complete the official authorization screen.
3. Map the client's **Operating Bank Account**, **Clearing Accounts** (Stripe/Shopify, if used), and **Merchant Fee Expense Account**.
4. Leave **Auto-Post** unchecked for the first 1–2 runs if you want to review every match in 1-Click Queue before enabling auto-posting.
