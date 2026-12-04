from odoo import models


class StockPicking(models.Model):
    _inherit = 'stock.picking'

    def _action_done(self):
        """Post the cost entry of samples that are fully delivered by these pickings."""
        res = super()._action_done()
        self.sale_id.filtered('is_sample')._sample_after_delivery()
        return res
