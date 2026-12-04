from . import models
from . import wizard

FAI_DIGITS = 4


def post_init_hook(env):
    """First-article tolerances are often given in microns (e.g. 52.000 +/- 0.015 mm): Quality stores limits and
    measures with the "Quality Tests" precision (2 digits by default), which would round them. Raise it to 4
    digits unless it is already finer."""
    precision = env.ref('quality.decimal_quality', raise_if_not_found=False)
    if precision and precision.digits < FAI_DIGITS:
        precision.digits = FAI_DIGITS


def uninstall_hook(env):
    """FAI characteristics are quality control points: once the app is gone nothing would keep them out of
    the standard check generation, so they are removed with their inspection checks."""
    checks = env['quality.check'].sudo().search([('fai_id', '!=', False)])  # uninstall cleanup, all records
    checks.with_context(fai_force_write=True).unlink()
    env['quality.point'].sudo().with_context(active_test=False).search(  # uninstall cleanup, all records
        [('fai_product_tmpl_id', '!=', False)]).unlink()
