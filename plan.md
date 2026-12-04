# incipient_mrp_yield_overage pre-publish fixes

- ruff E741: renamed lambda variable `l` to `line` (wizard line 37, tests lines 43 and 108). No behaviour change.
- odoo_checks: added short same-line `#` reasons to every `.sudo(` call in models/mrp_production.py and
  models/mrp_consumption_variance.py. One call was split over two lines to stay under 120 chars.
- Existing tests (tests/test_yield_overage.py) already cover the main flow, so no new test file was added.
- Not changed: `search_count` in a loop in `_check_code_unique` (warning only, fixing would alter behaviour).
- For a human to decide: website has no https:// scheme, deprecated `description` key, OPL-1 with a price
  (App Store `support`/category policy), no README.
- Not verified here: install and tests (no Postgres reachable from the implementer step); verifier runs them.
- pylint-odoo follow-up: dropped redundant `string='Currency'` on `currency_id` (mrp_consumption_variance.py) and
  changed `with_context(res['context'])` to `with_context(**res['context'])` in the tests (4 places). No behaviour change.
- pylint-odoo W8113: dropped redundant string= on unit_cost (variance), company_id (reason), yield_currency_id (bom); labels unchanged.
