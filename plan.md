# incipient_mrp_dispatch_scheduler - App Store pre-publish check

Changed: nothing in the module. No code change was needed.

Checked (static only):
- `ruff check --config .github/linters/ruff-odoo.toml` passes.
- `odoo_checks.py` reports no findings.
- Manifest XML ids, xpath targets and Gantt attributes were checked against the Odoo 19 and enterprise source.
- The module already has 14 tests in `tests/test_dispatch_scheduler.py`, imported from `tests/__init__.py`. They make no external calls, so nothing needed mocking.

Not done: a real install and test run. This sandbox has only the Postgres client and no server, so Odoo can't start.

Needs a human decision (metadata, not invented):
- Manifest has no `support` or `maintainer` key, and there is no README.
- The website value has no http(s):// scheme. The sibling modules use the same style.
- pylint-odoo flags the OPL-1 license and the category 'Supply Chain/Manufacturing' for a priced module.
