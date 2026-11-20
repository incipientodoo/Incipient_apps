from odoo import api, fields, models


class MrpProduction(models.Model):
    _inherit = 'mrp.production'

    incipient_secondary_uom_id = fields.Many2one(related='product_id.incipient_secondary_uom_id', store=True)
    incipient_secondary_qty = fields.Float(
        string='Secondary Qty', digits='Product Unit', store=True,
        compute='_compute_incipient_secondary_qty')
    incipient_secondary_display = fields.Char(string='Secondary', compute='_compute_incipient_secondary_display')

    @api.depends('product_qty', 'product_uom_id', 'product_id.incipient_secondary_uom_id.factor',
                 'product_id.incipient_secondary_uom_id')
    def _compute_incipient_secondary_qty(self):
        """Convert the quantity to produce into the product's secondary unit."""
        for production in self:
            production.incipient_secondary_qty = production.product_id and \
                production.product_id._incipient_secondary_qty(production.product_qty, production.product_uom_id) or 0.0

    @api.depends('incipient_secondary_qty', 'incipient_secondary_uom_id')
    def _compute_incipient_secondary_display(self):
        """Format the secondary quantity with its unit for the manufacturing order."""
        for production in self:
            production.incipient_secondary_display = production.product_id._incipient_format_qty(
                production.incipient_secondary_qty, production.incipient_secondary_uom_id)
