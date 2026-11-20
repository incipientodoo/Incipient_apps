from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = 'product.template'

    ppv_target_price_count = fields.Integer(compute='_compute_ppv_target_price_count', string='Target Prices')

    def _compute_ppv_target_price_count(self):
        """Count the target prices defined for the product, for the smart button."""
        counts = dict(self.env['purchase.target.price']._read_group(
            [('product_tmpl_id', 'in', self.ids)], ['product_tmpl_id'], ['__count']))
        for template in self:
            template.ppv_target_price_count = counts.get(template._origin, 0)

    def action_view_ppv_target_prices(self):
        """Open the target prices of this product, defaulting new ones to its variant."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_purchase_price_variance.action_purchase_target_price')
        action['domain'] = [('product_tmpl_id', '=', self.id)]
        action['context'] = {'default_product_id': self.product_variant_id.id}
        return action

    def action_view_ppv_price_history(self):
        """Open the purchase price history (targets, orders, bills) of this product."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id(
            'incipient_purchase_price_variance.action_purchase_price_history')
        action['domain'] = [('product_tmpl_id', '=', self.id)]
        action['context'] = {}
        return action
