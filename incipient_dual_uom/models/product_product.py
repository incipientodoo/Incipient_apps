from odoo import api, fields, models
from odoo.tools.misc import formatLang


class ProductProduct(models.Model):
    _inherit = 'product.product'

    incipient_secondary_qty_available_display = fields.Char(
        string='On Hand (Secondary)', compute='_compute_incipient_secondary_qty_available')
    incipient_secondary_free_qty_display = fields.Char(
        string='Free to Use (Secondary)', compute='_compute_incipient_secondary_qty_available')

    def _incipient_secondary_qty(self, qty, uom):
        """Return ``qty`` (expressed in ``uom``) in the product's secondary unit, or 0.0."""
        self.ensure_one()
        secondary = self.incipient_secondary_uom_id
        if not secondary or not qty or not uom or not uom._has_common_reference(secondary):
            return 0.0
        return uom._compute_quantity(qty, secondary, round=False)

    def _incipient_format_qty(self, qty, uom):
        """Format a quantity with its unit for display, e.g. "40.00 Bag (50 lb)"."""
        if not uom:
            return False
        return f"{formatLang(self.env, qty, dp='Product Unit')} {uom.name}"

    @api.depends('qty_available', 'free_qty', 'uom_id', 'incipient_secondary_uom_id')
    @api.depends_context('lot_id', 'owner_id', 'package_id', 'from_date', 'to_date', 'location', 'warehouse_id',
                         'allowed_company_ids')
    def _compute_incipient_secondary_qty_available(self):
        """Show the on-hand and free-to-use quantities in the secondary unit."""
        for product in self:
            secondary = product.incipient_secondary_uom_id
            product.incipient_secondary_qty_available_display = product._incipient_format_qty(
                product._incipient_secondary_qty(product.qty_available, product.uom_id), secondary)
            product.incipient_secondary_free_qty_display = product._incipient_format_qty(
                product._incipient_secondary_qty(product.free_qty, product.uom_id), secondary)
