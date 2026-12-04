# incipient_sale_ship_rules – App Store pre-publish pass

Lint-only fixes (no behaviour/UI/version change), all inside incipient_sale_ship_rules/:
- models/stock_picking.py: wrapped E501 line in `_ship_units`; replaced assigned lambda (E731) with nested `def names`;
  moved sudo() justification comments onto the same line (odoo_checks).
- report/ship_rule_override.py: wrapped E501 line (local `partner` variable, same result).
- tests/test_ship_rules.py: same-line comment on `.sudo()` call.

Tests: existing suite (tests/test_ship_rules.py, imported in tests/__init__.py) kept as is; no HTTP calls.
Not run here: PostgreSQL is unavailable in this environment, so install/tests are left to the verifier.
ruff and odoo_checks pass on the module.

Human decisions: manifest `website` has no URL scheme (left unchanged). No metadata is missing
(author, license OPL-1, price 29 USD, banner, index.html all present).
pylint-odoo informational warnings (prefer-env-translation etc.) left alone as out of scope.
