# -*- coding: utf-8 -*-
from odoo import models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    def write(self, vals):
        res = super().write(vals)
        if 'purchase_method' in vals and not self.env.context.get('match_sync_running'):
            # The bill control policy decides whether bills are checked against received or ordered quantities.
            self.env['account.move']._match_recheck_open_bills(
                [('invoice_line_ids.product_id.product_tmpl_id', 'in', self.ids)])
        return res
