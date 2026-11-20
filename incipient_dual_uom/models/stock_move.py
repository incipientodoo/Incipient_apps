from odoo import api, fields, models


class StockMove(models.Model):
    _inherit = 'stock.move'

    incipient_secondary_uom_id = fields.Many2one(related='product_id.incipient_secondary_uom_id', store=True)
    incipient_secondary_qty = fields.Float(
        string='Secondary Demand', digits='Product Unit', store=True,
        compute='_compute_incipient_secondary_qty')
    incipient_secondary_quantity = fields.Float(
        string='Secondary Quantity', digits='Product Unit', store=True,
        compute='_compute_incipient_secondary_qty')
    incipient_secondary_display = fields.Char(
        string='Secondary Demand (Unit)', compute='_compute_incipient_secondary_display')
    incipient_secondary_quantity_display = fields.Char(
        string='Secondary Quantity (Unit)', compute='_compute_incipient_secondary_display')

    @api.depends('product_uom_qty', 'quantity', 'product_uom', 'product_id.incipient_secondary_uom_id.factor',
                 'product_id.incipient_secondary_uom_id')
    def _compute_incipient_secondary_qty(self):
        """Convert the demand and the reserved/done quantity into the product's secondary unit."""
        for move in self:
            product = move.product_id
            move.incipient_secondary_qty = product and product._incipient_secondary_qty(
                move.product_uom_qty, move.product_uom) or 0.0
            move.incipient_secondary_quantity = product and product._incipient_secondary_qty(
                move.quantity, move.product_uom) or 0.0

    @api.depends('incipient_secondary_qty', 'incipient_secondary_quantity', 'incipient_secondary_uom_id')
    def _compute_incipient_secondary_display(self):
        """Format the secondary demand and quantity with their unit for transfers."""
        for move in self:
            uom = move.incipient_secondary_uom_id
            move.incipient_secondary_display = move.product_id._incipient_format_qty(
                move.incipient_secondary_qty, uom)
            move.incipient_secondary_quantity_display = move.product_id._incipient_format_qty(
                move.incipient_secondary_quantity, uom)
