from odoo import api, fields, models


class SaleOrderLine(models.Model):
    _inherit = 'sale.order.line'

    incipient_secondary_uom_id = fields.Many2one(related='product_id.incipient_secondary_uom_id', store=True)
    incipient_secondary_qty = fields.Float(
        string='Secondary Qty', digits='Product Unit', store=True,
        compute='_compute_incipient_secondary_qty')
    incipient_secondary_display = fields.Char(string='Secondary', compute='_compute_incipient_secondary_display')

    @api.depends('product_uom_qty', 'product_uom_id', 'product_id.incipient_secondary_uom_id.factor',
                 'product_id.incipient_secondary_uom_id')
    def _compute_incipient_secondary_qty(self):
        """Convert the ordered quantity into the product's secondary unit."""
        for line in self:
            line.incipient_secondary_qty = line.product_id and line.product_id._incipient_secondary_qty(
                line.product_uom_qty, line.product_uom_id) or 0.0

    @api.depends('incipient_secondary_qty', 'incipient_secondary_uom_id')
    def _compute_incipient_secondary_display(self):
        """Format the secondary quantity with its unit for the sales line."""
        for line in self:
            line.incipient_secondary_display = line.product_id._incipient_format_qty(
                line.incipient_secondary_qty, line.incipient_secondary_uom_id)
