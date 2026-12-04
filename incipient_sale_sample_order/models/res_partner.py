from odoo import fields, models


class ResPartner(models.Model):
    _inherit = 'res.partner'

    sample_order_count = fields.Integer(
        string='Samples', compute='_compute_sample_order_count', groups='sales_team.group_sale_salesman')

    def _compute_sample_order_count(self):
        """Count the samples of the customer and its contacts (FR-09)."""
        SaleOrder = self.env['sale.order']
        for partner in self:
            partner.sample_order_count = SaleOrder.search_count(
                [('is_sample', '=', True), ('partner_id', 'child_of', partner.commercial_partner_id.ids)]
            ) if partner.id else 0

    def action_view_samples(self):
        """Open the sample history of the customer and its contacts (FR-09)."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('incipient_sale_sample_order.action_sale_sample_orders')
        action['domain'] = [('is_sample', '=', True),
                            ('partner_id', 'child_of', self.commercial_partner_id.id)]
        action['context'] = {'default_is_sample': True, 'default_partner_id': self.id}
        return action
