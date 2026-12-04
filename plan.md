# incipient_mrp_recipe_substitution: App Store pre-publish lint pass

- Ruff: wrapped two E501 lines in models/mrp_production.py; renamed `lambda l` to `lambda line` (E741) in tests.
- odoo_checks: added short same-line reason comments to the 8 `.sudo()` calls (no behaviour change).
- Left as is: `.browse()` in a loop at mrp_production.py:96 (advisory warning; fixing it would change logic).
- Not changed: the module already ships tests (~20), manifest metadata, banner and index.html.
- Install/tests not run here (no Postgres / odoo import); the verifier should run them.
- Human decision: manifest website is 'www.incipientcorp.com' without a scheme.
