# incipient_mrp_first_article_inspection - App Store pre-publish pass

Changed (lint only, no behaviour change, no version bump):
- models/quality.py: removed unused `UserError` import (the only ruff F401 under .github/linters/ruff-odoo.toml).
- Added a short same-line justification comment to every `.sudo()` call (models, __init__.py, one test) so
  odoo_checks.py no longer flags them.

Not done: a fresh-DB install and test run could not be executed here (no PostgreSQL server binaries, no Odoo
runtime). The module already ships 21 tests (tests/test_first_article_inspection.py, imported in tests/__init__.py),
none calling outside services, so no test file was added.

Needs a human decision: manifest `website` has no https:// scheme; `post_init_hook` raises the global
"Quality Tests" decimal precision to 4; N+1 search in `product_template._compute_fai_status` left as is.
No i18n folder exists. Author, license, price, banner and static/description/index.html are all present.
