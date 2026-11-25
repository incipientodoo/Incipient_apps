from odoo import models
from odoo.exceptions import UserError

from .stock_quant import CTX_SKIP


class ProductProduct(models.Model):
    _inherit = 'product.product'

    def _inverse_qty_available(self):
        """Editing the quantity on hand from the product form would create an adjustment without a reason."""
        if not self.env.context.get(CTX_SKIP) and not self.env.context.get('skip_qty_available_update'):
            warehouse = self.env['stock.warehouse'].search([('company_id', '=', self.env.company.id)], limit=1)
            for product in self:
                if not (product.type == 'consu' and product.is_storable and warehouse
                        and product.uom_id.compare(product.qty_available, 0.0) >= 0):
                    continue
                on_hand = sum(self.env['stock.quant']._gather(product, warehouse.lot_stock_id).mapped('quantity'))
                if product.uom_id.compare(on_hand, product.qty_available) != 0:
                    raise UserError(self.env._(
                        'Every inventory adjustment needs a reason. Update the quantity of "%s" from '
                        'Inventory > Physical Inventory and apply it with a reason.', product.display_name))
        return super()._inverse_qty_available()
