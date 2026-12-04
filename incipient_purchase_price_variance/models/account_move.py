from odoo import models


class AccountMove(models.Model):
    _inherit = 'account.move'

    def _post(self, soft=True):
        """Freeze the price variance of vendor bill and refund lines with the targets valid at posting time."""
        # Record the variance with the targets valid at posting time; it is kept afterwards.
        self.filtered(lambda m: m.move_type in ('in_invoice', 'in_refund')).invoice_line_ids._ppv_recompute()
        return super()._post(soft=soft)
