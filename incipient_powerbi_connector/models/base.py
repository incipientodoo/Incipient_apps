from odoo import models
from odoo.tools import SQL


class Base(models.AbstractModel):
    """Tell the deletion log trigger which Odoo user is deleting records."""
    _inherit = 'base'

    def unlink(self):
        """Store the current user in the transaction, so the deletion trigger can log who deleted.

        ``set_config(..., true)`` lasts until the end of the transaction only, and cascaded
        deletions (order lines with their order) run in the same transaction, so they get it too.
        """
        if self:
            self.env.cr.execute(SQL("SELECT set_config('incipient_powerbi.uid', %s, true)", str(self.env.uid)))
        return super().unlink()
