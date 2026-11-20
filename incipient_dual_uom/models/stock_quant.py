from odoo import api, fields, models


class StockQuant(models.Model):
    _inherit = 'stock.quant'

    incipient_secondary_display = fields.Char(
        string='On Hand (Secondary)', compute='_compute_incipient_secondary_display')

    @api.depends('quantity', 'product_uom_id', 'product_id.incipient_secondary_uom_id')
    def _compute_incipient_secondary_display(self):
        """Show the quant's on-hand quantity in the product's secondary unit."""
        for quant in self:
            product = quant.product_id
            quant.incipient_secondary_display = product._incipient_format_qty(
                product._incipient_secondary_qty(quant.quantity, quant.product_uom_id),
                product.incipient_secondary_uom_id) if product else False
