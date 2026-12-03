from odoo import api, fields, models


class CrmLead(models.Model):
    _inherit = 'crm.lead'

    sample_order_ids = fields.One2many(
        'sale.order', 'opportunity_id', string='Samples', domain=[('is_sample', '=', True)])
    sample_count = fields.Integer(
        string='Number of Samples', compute='_compute_sample_data', groups='sales_team.group_sale_salesman')
    sample_cost_total = fields.Monetary(
        string='Sample Cost', compute='_compute_sample_data', currency_field='company_currency',
        groups='sales_team.group_sale_salesman')

    @api.depends('sample_order_ids.state', 'sample_order_ids.sample_cost')
    def _compute_sample_data(self):
        """Count the non-cancelled samples of the opportunity and sum their cost (FR-09)."""
        for lead in self:
            samples = lead.sample_order_ids.filtered(lambda o: o.state != 'cancel')
            lead.sample_count = len(samples)
            lead.sample_cost_total = sum(samples.mapped('sample_cost'))

    def action_new_sample(self):
        """Create a sample order from the opportunity (business flow step 1)."""
        self.ensure_one()
        context = self._prepare_opportunity_quotation_context()
        context.update(default_is_sample=True)
        return {
            'type': 'ir.actions.act_window',
            'name': self.env._('New Sample'),
            'res_model': 'sale.order',
            'view_mode': 'form',
            'views': [(self.env.ref('sale.view_order_form').id, 'form')],
            'context': context,
        }

    def action_view_samples(self):
        """Open the sample history of the opportunity (FR-09)."""
        self.ensure_one()
        action = self.env['ir.actions.act_window']._for_xml_id('incipient_sale_sample_order.action_sale_sample_orders')
        action['domain'] = [('is_sample', '=', True), ('opportunity_id', '=', self.id)]
        context = self._prepare_opportunity_quotation_context()
        context.update(default_is_sample=True)
        action['context'] = context
        return action

    # Samples have their own smart button: keep them out of the opportunity's quotations and orders.
    def _get_lead_quotation_domain(self):
        return super()._get_lead_quotation_domain() + [('is_sample', '=', False)]

    def _get_lead_sale_order_domain(self):
        return super()._get_lead_sale_order_domain() + [('is_sample', '=', False)]

    def _get_action_view_sale_quotation_domain(self):
        return super()._get_action_view_sale_quotation_domain() + [('is_sample', '=', False)]
