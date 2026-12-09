from odoo import models

from .product import cost_history_context


class PurchaseOrderLine(models.Model):
    _inherit = 'purchase.order.line'

    def write(self, vals):
        if not {'price_unit', 'product_qty', 'product_uom', 'product_uom_id'} & set(vals):
            return super().write(vals)
        orders = self.order_id
        ctx = cost_history_context(
            self.env, 'receipt', source=orders if len(orders) == 1 else None,
            moves=self.move_ids.filtered(lambda m: m.state == 'done'), note=self.env._('Purchase price updated'))
        if not ctx:
            return super().write(vals)
        return super(PurchaseOrderLine, self.with_context(**ctx)).write(vals)
