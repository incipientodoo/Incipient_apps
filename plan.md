# incipient_sale_blanket_order: App Store pre-publish fixes

Tested: fresh-DB install (no warnings); the module's 24 existing tests (24/24 pass, no HTTP calls); ruff and odoo_checks.

Fixed:
- Bug: `_manager_users` raised AccessError for salespeople (over-release approval request, extension request) because
  `res.company` was read as the caller. It now reads the manager group with `sudo()` (justified in a same-line comment).
- Test `test_ac04`: orderpoint is now `trigger='manual'`; an auto orderpoint created a receipt on SO confirm and offset the demand.
- Lint: unused `api` import, E501 (6 lines), E741 ambiguous `l` (4 places). Added same-line justification comments to existing `.sudo()` calls.

Human decisions / notes:
- Manifest website `www.incipientcorp.com` has no `https://`; left as is. Nothing else missing (author, license, price, images, index.html present).
- odoo_checks still warns (non-blocking) about ORM calls in loops: sale_blanket_order.py:166, stock_warehouse_orderpoint.py:88/103/104. Not refactored (behaviour risk).
- Not checked: orderpoint `trigger='auto'` behaviour with `purchase_stock` installed.

Round 2: removed redundant `string=` attributes (pylint W8113) on fields whose label equals the auto-generated one; labels unchanged.
