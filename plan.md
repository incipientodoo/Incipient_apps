# incipient_sale_sample_order - App Store pre-publish test

Tested: fresh-DB install with deps (rc=0, no module WARNING/ERROR), module tests (0 failed of 17),
`ruff check` (ruff-odoo.toml) and `.github/scripts/odoo_checks.py`.

Fixed (no behaviour change):
- ruff E741: renamed lambda variable `l` in models/sale_order.py, models/sale_order_line.py, tests.
- ruff E501: wrapped one long line in tests/test_sale_sample_order.py.
- odoo_checks: added short same-line `# reason` comments to 13 `.sudo(` calls in models/sale_order.py.

Needs a human decision (left untouched):
- N+1 warnings: `search_count` in a loop (models/res_partner.py:14) and `search` in a loop
  (`_sample_detect_conversions`, models/sale_order.py). Batching would change behaviour.
- manifest `website` has no `https://` scheme; no i18n/ folder. Not changed.
- Manifest has license, author, website, price, currency, banner and index.html: nothing missing.

Round 2 (pylint-odoo):
- W8113: dropped redundant `string=` (equal to the default label) on fields in models/sale_order.py,
  models/sale_order_line.py, models/res_company.py, report/sale_sample_report.py, wizard/sale_sample_outcome_wizard.py.
- W8110: `_compute_price_unit/_discount/_qty_to_invoice/_invoice_status` now return the `super()` result.
No behaviour change.
