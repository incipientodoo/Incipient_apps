# incipient_powerbi_connector – App Store pre-publish fixes

- Module already has tests (`tests/test_powerbi_connector.py`, HttpCase, no outside calls); no new test file added.
- Fixed ruff E501 (4 lines) by wrapping: `models/powerbi_api_log.py`, `models/powerbi_model.py`, `wizard/powerbi_token_show.py`.
- Fixed odoo_checks sudo() warnings: short same-line `# sudo: ...` comments in controllers, models and tests.
- No behaviour, UI, manifest or version changes.
- Left: odoo_checks "search_count in loop" in `models/powerbi_model.py` (per-record domain validation, cannot be batched).
- Not verified: install/tests could not run (only PostgreSQL client binaries here, no server).
- Human decision: manifest `website` has no scheme (`www.incipientcorp.com`). license, author, price, banner, index.html all present.
