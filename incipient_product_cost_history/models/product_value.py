from odoo import api, models

from .product import cost_history_context


class ProductValue(models.Model):
    _inherit = 'product.value'

    @api.model_create_multi
    def create(self, vals_list):
        # A valuation adjustment of a stock move (or of a lot) revalues the product and moves its cost.
        move_ids = [vals['move_id'] for vals in vals_list if vals.get('move_id')]
        has_lot = any(vals.get('lot_id') and vals.get('product_id') for vals in vals_list)
        ctx = {}
        if move_ids or has_lot:
            ctx = cost_history_context(
                self.env, 'revaluation', moves=self.env['stock.move'].browse(move_ids),
                note=self.env._('Valuation adjustment'))
        if not ctx:
            return super().create(vals_list)
        records = super(ProductValue, self.with_context(**ctx)).create(vals_list)
        return records.with_env(self.env)
