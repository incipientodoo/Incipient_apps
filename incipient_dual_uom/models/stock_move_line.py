from odoo import api, fields, models


class StockMoveLine(models.Model):
    _inherit = 'stock.move.line'

    incipient_secondary_uom_id = fields.Many2one(related='product_id.incipient_secondary_uom_id')
    incipient_secondary_qty = fields.Float(
        string='Secondary Quantity', digits='Product Unit',
        compute='_compute_incipient_secondary_qty')

    @api.depends('quantity', 'product_uom_id', 'product_id.incipient_secondary_uom_id.factor',
                 'product_id.incipient_secondary_uom_id')
    def _compute_incipient_secondary_qty(self):
        """Convert the detailed operation quantity into the product's secondary unit."""
        for line in self:
            line.incipient_secondary_qty = line.product_id and line.product_id._incipient_secondary_qty(
                line.quantity, line.product_uom_id) or 0.0
