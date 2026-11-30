from . import models
from . import wizard


def _post_init_match_open_bills(env):
    """Evaluate the open vendor bills linked to purchase orders once the module is installed."""
    env['account.move']._match_recheck_open_bills()
